"""Eurus' voice with a paused session: who answered, the cap and the queue."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from eurus.adapters.livekit.acp_rpc import AcpVoice
from eurus.agent.tool_search import user_spoke
from tests.adapters.livekit.test_acp_rpc import make_room, make_runtime

pytestmark = pytest.mark.asyncio


def request(rid="q-1", kind="choice", session="s1"):
    card = {"kind": kind, "title": "¿Formato?", "options": [{"id": "iso", "label": "ISO"}]}
    return {"id": rid, "session": session, "kind": "question", "card": card,
            "userOnly": kind == "plan"}  # fmt: skip


async def voice_with(*requests):
    runtime, callbacks = make_runtime()
    runtime.agent.base_tools = []
    core = SimpleNamespace(call=AsyncMock(return_value={"ok": True}), listeners=[], on_connect=[])
    voice = AcpVoice(make_room(), runtime, core=core)
    for r in requests:
        await voice._on_core_event({"ev": "request", "request": r})
    return voice, core, runtime


async def answer(voice, **args) -> dict:
    return json.loads(await voice.questions._answer_tool(args))


async def test_who_answered_is_decided_by_the_users_turns():
    voice, core, _ = await voice_with(request())
    assert (await answer(voice, option="iso"))["code"] == "source_required"
    assert await answer(voice, option="iso", source="la spec") == {"ok": True, "by": "eurus"}
    assert core.call.await_args.kwargs["by"] == "eurus"
    assert (await answer(voice, question_id="q-1", option="iso"))["code"] == "already_answered"
    await voice._on_core_event({"ev": "request", "request": request("q-2")})
    voice._user_turn()
    assert await answer(voice, option="iso", text="ese") == {"ok": True, "by": "user"}


async def test_approvals_are_the_users_and_eurus_has_a_cap():
    voice, core, _ = await voice_with(request(kind="plan"))
    assert (await answer(voice, option="iso", source="x"))["code"] == "user_only"
    core.call.assert_not_awaited()
    voice._user_turn()
    assert (await answer(voice, option="iso"))["by"] == "user"
    voice.auto_replies["s1"] = voice.agents_cfg["auto_reply_limit"]
    await voice._on_core_event({"ev": "request", "request": request("q-2")})
    assert (await answer(voice, option="iso", source="x"))["code"] == "auto_reply_limit"


async def test_listing_ambiguity_and_the_tool_appears_with_the_first_question():
    voice, _, runtime = await voice_with(request("q-1"), request("q-2", session="s2"))
    assert runtime.agent.base_tools == [voice.questions.tool]
    assert [q["question_id"] for q in (await answer(voice))["questions"]] == ["q-1", "q-2"]
    assert (await answer(voice, option="iso", source="x"))["code"] == "which"


async def test_once_said_it_stops_holding_the_notices_and_stays_open():
    voice, _, runtime = await voice_with(request())
    pending = voice.questions.open["q-1"]
    assert voice.queue._blocked()
    assert await voice.ask(voice.queue.find("acp", "q-1"))
    assert "¿Formato?" in runtime.session.generate_reply.call_args.kwargs["instructions"]
    voice.questions.said()
    assert not voice.queue._blocked() and voice.questions.open.open("q-1") is pending
    await voice._on_core_event({"ev": "resolved", "request": "q-1"})
    assert not voice.questions.open
    voice.queue.task and voice.queue.task.cancel()


class Speech:
    def __init__(self):
        self.interrupted = False

    def done(self):
        return self.interrupted

    def interrupt(self):
        self.interrupted = True


async def test_answered_card_clears_notices_and_cuts_only_its_own_speech():
    voice, core, runtime = await voice_with(request(), request("q-2", session="s2"))
    runtime.session.generate_reply.return_value = speech = Speech()
    assert await voice.ask(voice.queue.find("acp", "q-1"))
    await voice._on_core_event({"ev": "resolved", "request": "q-2"})
    assert not speech.interrupted  # another card: what sounds goes on
    await voice._on_core_event({"ev": "resolved", "request": "q-1", "option": "iso"})
    assert speech.interrupted and voice.queue.entries == []
    # Its turn's message arrives late: the question is no longer news.
    late = {"session": "s1", "turnId": "t1", "response": "Te pregunto", "stopReason": "end_turn",
            "question": "q-1", "asked": True}  # fmt: skip
    await voice.acp_response(SimpleNamespace(payload=json.dumps(late)))
    assert voice.queue.entries == []
    voice.queue.task and voice.queue.task.cancel()


async def test_answered_card_clears_notices_without_cutting_eurus_own_answer():
    voice, core, runtime = await voice_with(request())
    runtime.session.generate_reply.return_value = speech = Speech()
    await voice.ask(voice.queue.find("acp", "q-1"))

    async def respond(op, **args):  # the event gets here before the reply does
        await voice._on_core_event({"ev": "resolved", "request": args["request"]})
        return {"ok": True}

    core.call = respond
    assert (await answer(voice, option="iso", source="la spec"))["ok"]
    assert not speech.interrupted and voice.queue.entries == []
    voice.queue.task and voice.queue.task.cancel()


async def test_answered_card_clears_notices_of_a_permission_too():
    voice, _, runtime = await voice_with()
    runtime.session.generate_reply.return_value = speech = Speech()
    options = [{"optionId": "ok", "name": "Sí", "kind": "allow_once"}]
    voice._permission_from_core({"id": "p-1", "kind": "permission", "options": options})
    for _ in range(5):
        await asyncio.sleep(0)
    await voice._ask(voice.pending["p-1"])
    await voice._on_core_event({"ev": "resolved", "request": "p-1"})
    for _ in range(5):
        await asyncio.sleep(0)
    assert speech.interrupted and voice.queue.entries == []
    voice.queue.task and voice.queue.task.cancel()


def turn(turn_id, **extra):
    payload = {"session": "s1", "turnId": turn_id, "response": "Texto", "stopReason": "end_turn"}
    return SimpleNamespace(payload=json.dumps({**payload, **extra}))


async def test_acknowledgement_not_announced_but_an_error_or_a_question_is():
    voice, _, runtime = await voice_with()
    await voice.acp_response(turn("turn-ack-1-a"))
    assert voice.queue.entries == []
    assert runtime.bus.emit.await_args.args[1]["response"] == "Texto"  # kept in the activity
    assert json.loads(await voice.acp_response(turn("turn-ack-1-a")))["duplicate"]
    await voice.acp_response(turn("turn-ack-2-b", stopReason="error"))
    assert [e.key for e in voice.queue.entries] == [("s1", "turn-ack-2-b")]
    await voice._on_core_event({"ev": "request", "request": request("q-3")})
    await voice.acp_response(turn("turn-ack-3-c", question="q-3", asked=True))
    assert voice.queue.find("acp", "q-3")
    voice.queue.task and voice.queue.task.cancel()


async def test_work_results_still_announced():
    voice, _, _ = await voice_with()
    await voice.acp_response(turn("turn-1-a"))
    await voice.acp_response(turn("turn-code-2"))
    # Eurus raised the card during this turn and it is already answered: its result is news.
    await voice.acp_response(turn("turn-3", question="q-gone", asked=False))
    assert [e.turn_id for e in voice.queue.entries] == ["turn-1-a", "turn-code-2", "turn-3"]
    voice.queue.task and voice.queue.task.cancel()


def notes(runtime) -> list[str]:
    calls = runtime.agent.update_chat_ctx.await_args_list
    return [c.args[0].items[-1].text_content for c in calls]


async def test_screen_answer_is_noted():
    voice, _, runtime = await voice_with(request())
    event = {"ev": "resolved", "request": "q-1", "option": "iso", "by": "user", "text": "ese"}
    await voice._on_core_event(event)
    assert notes(runtime) == [
        "El usuario ya respondió en pantalla «¿Formato?»: ISO («ese»). "
        "Ya no está pendiente: no lo preguntes ni lo anuncies."
    ]
    item = runtime.agent.update_chat_ctx.await_args.args[0].items[-1]
    assert item.role == "user" and not user_spoke(item)
    voice.queue.task and voice.queue.task.cancel()


async def test_own_answer_is_not_noted():
    voice, core, runtime = await voice_with(request())

    async def respond(op, **args):  # the event gets here before the reply does
        await voice._on_core_event({"ev": "resolved", "request": "q-1", "option": "iso"})
        return {"ok": True}

    core.call = respond
    assert (await answer(voice, option="iso", source="la spec"))["ok"]
    assert notes(runtime) == []
    voice.queue.task and voice.queue.task.cancel()


async def test_closed_question_is_noted():
    voice, _, runtime = await voice_with(request())
    await voice._on_core_event({"ev": "resolved", "request": "q-1", "option": None})
    assert notes(runtime)[0].startswith("«¿Formato?» se cerró sin respuesta. Ya no está")
    voice.queue.task and voice.queue.task.cancel()


async def test_screen_permission_is_noted():
    voice, _, runtime = await voice_with()
    options = [{"optionId": "ok", "name": "Sí", "kind": "allow_once"}]
    call = {"title": "git push"}
    voice._permission_from_core(
        {"id": "p-1", "kind": "permission", "options": options, "toolCall": call}
    )
    for _ in range(5):
        await asyncio.sleep(0)
    await voice._on_core_event({"ev": "resolved", "request": "p-1", "option": "ok"})
    assert notes(runtime)[0].startswith("El usuario ya respondió en pantalla «git push»: Sí.")
    voice.queue.task and voice.queue.task.cancel()
