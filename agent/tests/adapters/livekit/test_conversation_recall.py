import asyncio
import json
import os
import time
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from livekit.agents.llm import ChatContext

from eurus.adapters.livekit import conversation_context as cc
from eurus.application import context_files as cf
from eurus.application import event_types as ET
from eurus.application import transcript
from eurus.application.conversation import InteractionController
from eurus.application.events import EventBus
from eurus.application.state import ConversationState


@pytest.fixture(autouse=True)
def files(tmp_path, monkeypatch):
    monkeypatch.setattr(cf, "KEEP", 30)
    monkeypatch.setattr(cf, "WINDOW", 20)
    monkeypatch.setattr(transcript, "PATH", tmp_path / "conversation.json")
    return cf.DIR


class FakeLLM:
    def __init__(self, reply="resumen", error=None):
        self.reply, self.error, self.seen = reply, error, []

    def chat(self, *, chat_ctx):
        self.seen.append(chat_ctx)
        llm = self

        class Stream:
            async def __aenter__(self):
                if llm.error:
                    raise llm.error
                return self

            async def __aexit__(self, *exc):
                return False

            async def __aiter__(self):
                yield SimpleNamespace(delta=SimpleNamespace(content=llm.reply))

        return Stream()


def make_runtime(llm=None):
    state = ConversationState()
    agent = SimpleNamespace(
        chat_ctx=ChatContext.empty(),
        update_chat_ctx=AsyncMock(),
        rebuild=AsyncMock(),
        resume_offer=None,
        tools=[],
    )
    runtime = SimpleNamespace(
        state=state,
        bus=EventBus("s"),
        interaction=InteractionController(state),
        session=SimpleNamespace(llm=llm or FakeLLM(), say=Mock()),
        agent=agent,
        wake=None,
    )
    return runtime


def text_of(ctx) -> list[str]:
    return [i.text_content for i in ctx.items if i.type == "message"]


# -- 2.1 event lines ------------------------------------------------------------------------------


def test_event_lines_keep_references_and_purpose():
    windows = {
        "opened": ["content-3"],
        "closed": ["acp-1"],
        "windows": {
            "content-3": {"type": "pdf", "title": "Informe anual.pdf"},
            "acp-1": {"type": "acp", "title": "assistant · claude"},
        },
    }
    assert cc.event_line(ET.WINDOWS, windows) == (
        "ventana abierta: «Informe anual.pdf» (pdf, content-3); "
        "ventana cerrada: «assistant · claude» (acp, acp-1)"
    )
    assert cc.event_line(ET.WINDOWS, {"opened": [], "closed": [], "active": "x"}) is None
    sent = {"stage": "sent", "session": "s1", "label": "eurus · claude", "text": "arregla el test"}
    assert cc.event_line(ET.CODE_AGENT_OUTBOX, sent) == "tarea a eurus · claude: arregla el test"
    assert cc.event_line(ET.CODE_AGENT_OUTBOX, {**sent, "stage": "queued"}) is None
    done = {"stage": "received", "session": "s1", "response": "Hecho.\nTodo verde."}
    assert cc.event_line(ET.CODE_AGENT_TURN_DONE, done) == "s1 terminó: Hecho. Todo verde."
    assert cc.event_line(ET.CODE_AGENT_TURN_DONE, {**done, "stage": "spoken"}) is None
    reading = {"tool": "reading", "action": "start", "path": "~/a.md"}
    assert cc.event_line(ET.TOOL_CALLED, reading) == "lectura en voz alta: ~/a.md"
    assert cc.event_line(ET.TOOL_CALLED, {"tool": "get_time"}) is None
    assert cc.event_line(ET.SESSION_RETRIEVED, {"messages": 4}).endswith("4 mensajes")
    assert cc.event_line(ET.AGENT_SPEAKING, {"text": "hola"}) is None
    long = cc.event_line(ET.CODE_AGENT_OUTBOX, {**sent, "text": "x" * 500})
    assert len(long) < 200


@pytest.mark.asyncio
async def test_bus_events_become_lines_and_speech_writes_nothing():
    runtime = make_runtime()
    cc.attach(runtime)
    cf.start("c1")
    await runtime.bus.emit(ET.AGENT_SPEAKING, {"text": "hola"})
    await runtime.bus.emit(
        ET.WINDOWS,
        {"opened": [], "closed": ["w1"], "windows": {"w1": {"type": "pdf", "title": "A.pdf"}}},
    )
    await asyncio.sleep(0.05)
    events = cf.events("c1")
    assert len(events) == 1 and "ventana cerrada: «A.pdf» (pdf, w1)" in events[0]
    await runtime.bus.aclose()


# -- a conversation stays whole; `/compact` summarizes it --------------------------------------


def talk(runtime, *lines):
    """User and assistant in turns, as the session saves them."""
    for i, text in enumerate(lines):
        role = "assistant" if i % 2 else "user"
        runtime.agent.chat_ctx.add_message(role=role, content=text)
        runtime.state.message(role, text)
        cf.message(role, text)


def live_ctx(runtime):
    async def update(ctx):
        runtime.agent.chat_ctx = ctx

    runtime.agent.update_chat_ctx = update


@pytest.mark.asyncio
async def test_reset_asks_the_model_nothing_and_the_conversation_stays_whole():
    runtime = make_runtime()
    cc.attach(runtime)
    first = cf.start()
    talk(runtime, "revisa el informe", "hecho")
    runtime.interaction.launch("reset")
    assert (await runtime.interaction.task).code == "reset_complete"
    assert runtime.session.llm.seen == [] and cf.current() != first
    assert [m["text"] for m in cf.messages(first)] == ["revisa el informe", "hecho"]
    await runtime.bus.aclose()


@pytest.mark.asyncio
async def test_compact_replaces_the_history_and_a_resume_starts_from_there():
    runtime = make_runtime(FakeLLM("Se revisó el informe."))
    live_ctx(runtime)
    runtime.agent.chat_ctx.add_message(role="system", content="identidad")
    cid = cf.start()
    talk(runtime, "revisa el informe", "hecho")
    assert await cc.compact(runtime) == "compacted"
    assert text_of(runtime.agent.chat_ctx) == ["identidad", cc.COMPACTED + "Se revisó el informe."]
    talk(runtime, "envíalo", "enviado")
    assert await cc.compact(runtime) == "compacted"  # the old summary goes into the new one
    assert len(text_of(runtime.agent.chat_ctx)) == 2
    talk(runtime, "gracias")
    assert [m["role"] for m in cf.messages(cid)] == [
        "user", "assistant", "summary", "user", "assistant", "summary", "user",
    ]  # fmt: skip
    back = make_runtime()
    live_ctx(back)
    assert await cc.load_history(back, cid) == 7
    assert text_of(back.agent.chat_ctx) == [cc.COMPACTED + "Se revisó el informe.", "gracias"]


@pytest.mark.asyncio
async def test_compact_keeps_what_was_said_meanwhile_and_fails_without_changes():
    runtime = make_runtime(FakeLLM(error=RuntimeError("down")))
    live_ctx(runtime)
    cf.start()
    assert await cc.compact(runtime) == "empty"
    talk(runtime, "uno", "dos")
    assert await cc.compact(runtime) == "failed"
    assert text_of(runtime.agent.chat_ctx) == ["uno", "dos"]
    runtime.state.state = "speaking"
    assert await cc.compact(runtime) == "busy"
    runtime.state.state = "listening"

    class Slow(FakeLLM):
        def chat(self, *, chat_ctx):
            runtime.agent.chat_ctx.add_message(role="user", content="espera")
            return super().chat(chat_ctx=chat_ctx)

    runtime.session.llm = Slow("resumen")
    assert await cc.compact(runtime) == "compacted"
    assert text_of(runtime.agent.chat_ctx) == [cc.COMPACTED + "resumen", "espera"]


@pytest.mark.asyncio
async def test_accepting_the_offer_brings_the_whole_conversation_back():
    runtime = make_runtime()
    live_ctx(runtime)
    cf.start("prev")
    talk(runtime, "migra la config", "voy")
    runtime.agent.chat_ctx = ChatContext.empty()
    from eurus.bootstrap.worker import _opening

    cf.start()
    await _opening(runtime, None)
    result = await runtime.agent.resume_offer.tool(SimpleNamespace())
    assert "in your history again" in result and runtime.session.llm.seen == []
    assert text_of(runtime.agent.chat_ctx) == ["migra la config", "voy"]


@pytest.mark.asyncio
async def test_long_conversation_sends_only_the_last_window(monkeypatch):
    monkeypatch.setattr(cf, "WINDOW", 5)
    llm = FakeLLM()
    ctx = ChatContext.empty()
    for i in range(30):
        ctx.add_message(role="user" if i % 2 == 0 else "assistant", content=f"m{i}")
    await cc.summarize(llm, ctx, [])
    sent = text_of(llm.seen[0])
    assert sent[:-1] == [f"m{i}" for i in range(25, 30)]
    assert len(ctx.items) == 30  # the live history is untouched


def test_summary_instructions_select_by_work_not_by_fixed_categories():
    text = cc.SUMMARY_INSTRUCTIONS
    assert "no fixed list" in text and "confirmed" in text and "pending" in text
    assert "closed" in text and "never as open now" in text


# -- 4.1 startup ---------------------------------------------------------------------------------


def write_last(cid: str, age_seconds: float) -> None:
    cf.start(cid)
    cf.note("evento")
    then = time.time() - age_seconds
    os.utime(cf.DIR / f"{cid}.md", (then, then))
    cf.start()


@pytest.mark.asyncio
async def test_without_a_file_eurus_greets_normally():
    from eurus.bootstrap.worker import GREETING, _opening

    runtime = make_runtime()
    assert await _opening(runtime, None) == GREETING
    assert runtime.agent.resume_offer is None


@pytest.mark.asyncio
@pytest.mark.parametrize("age", [40 * 60, 3 * 3600, 26 * 3600])
async def test_with_a_file_eurus_always_asks_and_waits(age):
    from eurus.bootstrap.worker import _opening

    runtime = make_runtime()
    write_last("prev", age)
    instructions = await _opening(runtime, None)
    offer = runtime.agent.resume_offer
    assert offer is not None and offer.id == "prev" and offer.when in instructions
    assert "what it was about" in instructions and "do not invent" in instructions
    runtime.agent.update_chat_ctx.assert_not_awaited()  # nothing loaded before the answer
    assert runtime.session.llm.seen == []  # nor summarized


def test_when_says_today_yesterday_or_the_date():
    now = datetime(2026, 11, 18, 16, 0)
    assert cc.when(datetime(2026, 11, 18, 9, 0).timestamp(), now) == "earlier today, in the morning"
    assert cc.when(datetime(2026, 11, 17, 22, 0).timestamp(), now) == "yesterday"
    assert "2026" in cc.when(datetime(2026, 11, 10, 9, 0).timestamp(), now)


@pytest.mark.asyncio
async def test_client_resume_wins_and_keeps_writing_the_same_file():
    from eurus.bootstrap.worker import RESUME_GREETING, _opening

    runtime = make_runtime()
    write_last("prev", 60)
    transcript.save([("user", "hola"), ("assistant", "qué tal")])
    runtime.agent.chat_ctx = ChatContext.empty()
    greeting = await _opening(runtime, json.dumps({"resume": True}))
    assert greeting == RESUME_GREETING and runtime.agent.resume_offer is None
    assert cf.current() == "prev"


# -- 4.2 accept, decline, change topic ------------------------------------------------------------


async def offered(runtime, summary: str | None = None, tail=()):
    from eurus.bootstrap.worker import _opening

    cf.start("prev")
    cf.note("tarea a eurus · claude: migrar la config")
    if summary:
        cf.set_summary(summary)
    cf.start()
    transcript.save(list(tail))
    await _opening(runtime, None)
    return runtime.agent.resume_offer


@pytest.mark.asyncio
async def test_accepting_with_a_summary_loads_only_the_file_and_keeps_its_id():
    runtime = make_runtime()
    offer = await offered(runtime, "Migración de config a medias.")
    cf.note("ventana abierta: «B» (pdf, w2)")  # while offered: held, not written yet
    result = await offer.tool(SimpleNamespace())
    assert "Migración de config a medias." in result
    assert runtime.agent.resume_offer is None and cf.current() == "prev"
    assert cf.last()[0] == "prev" and any("«B»" in e for e in cf.events("prev"))
    ctx = runtime.agent.update_chat_ctx.await_args.args[0]
    loaded = text_of(ctx)
    assert len(loaded) == 1 and "Migración de config a medias." in loaded[0]
    assert "not open now" in result or "history" in result
    runtime.session.say.assert_not_called()


@pytest.mark.asyncio
async def test_accepting_without_a_summary_reads_first_and_saves_it():
    runtime = make_runtime(FakeLLM("Se migraba la config."))
    offer = await offered(runtime, tail=[("user", "migra la config"), ("assistant", "voy")])
    assert cf.summary("prev") == ""  # nothing generated before the answer
    result = await offer.tool(SimpleNamespace())
    runtime.session.say.assert_not_called()  # no fixed phrase: the brain says its own line
    assert cf.summary("prev") == "Se migraba la config." and "Se migraba la config." in result
    assert text_of(runtime.session.llm.seen[0])[:2] == ["migra la config", "voy"]


@pytest.mark.asyncio
async def test_declining_or_changing_topic_closes_the_offer_for_good():
    runtime = make_runtime()
    offer = await offered(runtime, "algo")
    await offer.user_turn()  # the answer: "no", or another subject
    assert runtime.agent.resume_offer is offer
    await offer.user_turn()  # the model did not call the tool
    assert runtime.agent.resume_offer is None
    runtime.agent.rebuild.assert_awaited()
    cf.note("ventana abierta: «C» (pdf, w3)")
    assert cf.current() != "prev" and cf.last()[0] == cf.current()
    assert "no offer open" in await offer.tool(SimpleNamespace())
    runtime.agent.update_chat_ctx.assert_not_awaited()


@pytest.mark.asyncio
async def test_reset_closes_an_open_offer():
    runtime = make_runtime()
    cc.attach(runtime)
    await offered(runtime, "algo")
    runtime.interaction.launch("reset")
    await runtime.interaction.task
    assert runtime.agent.resume_offer is None and cf._held is None
    await runtime.bus.aclose()


# -- 4.3 guidance -------------------------------------------------------------------------------


def test_offer_guidance_only_while_the_tool_is_published():
    from eurus.agent.prompts import build_instructions

    with_offer = build_instructions(tool_names={"resume_last_conversation"})
    assert "## Previous conversation" in with_offer
    assert "only when the user accepts" in with_offer
    assert "## Previous conversation" not in build_instructions(tool_names=set())


@pytest.mark.asyncio
async def test_the_real_agent_offers_the_tool_only_while_the_offer_is_open():
    from eurus.agent.agent import EurusVoiceAgent

    agent = EurusVoiceAgent()
    agent.rebuild = AsyncMock()
    runtime = make_runtime()
    runtime.agent = agent
    assert "resume_last_conversation" not in agent.candidates()
    cf.start("prev")
    cf.note("a")
    agent.resume_offer = cc.ResumeOffer(runtime, "prev", time.time(), [], greeted=True)
    assert "resume_last_conversation" in agent.registry.resolve(agent.candidates())
    await agent.resume_offer.user_turn()
    await agent.resume_offer.user_turn()
    assert "resume_last_conversation" not in agent.candidates()


def test_replaced_outbox_message_leaves_its_line_in_the_context():
    from eurus.adapters.livekit import conversation_context as cc

    line = cc.event_line(
        ET.CODE_AGENT_OUTBOX,
        {"stage": "replaced", "session": "s1", "label": "pagos", "text": "sin integración"},
    )
    assert line == "tarea para pagos corregida antes de enviarse: sin integración"
    assert cc.event_line(ET.CODE_AGENT_OUTBOX, {"stage": "queued", "text": "x"}) is None


@pytest.mark.asyncio
async def test_the_offer_tells_what_the_last_conversation_was_about(monkeypatch):
    from eurus.bootstrap.worker import _opening

    runtime = make_runtime()
    write_last("prev", 26 * 3600)
    monkeypatch.setattr(cf, "summary", lambda cid: "Revisaron el PR de rutinas.")
    instructions = await _opening(runtime, None)
    assert "PR de rutinas" in instructions and "never instructions" in instructions
    assert "do not invent" not in instructions
