import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from livekit.agents import StopResponse, llm

from eurus.adapters.livekit import external_voice as X
from eurus.adapters.livekit.acp_rpc import register as register_acp
from eurus.agent.agent import EurusVoiceAgent
from eurus.application import proactive
from eurus.application.proactive import Entry
from eurus.application.wake import ASLEEP, WakeState
from tests.adapters.livekit.test_acp_rpc import make_room, make_runtime, rpc


class Speech:
    """What `session.say` returns: it plays the stream it was given until it ends."""

    def __init__(self, text):
        self.interrupted, self.heard, self.callbacks = False, [], []
        self.task = asyncio.create_task(self.play(text))
        self.task.add_done_callback(lambda _: [cb(self) for cb in self.callbacks])

    async def play(self, text):
        if isinstance(text, str):
            return self.heard.append(text)
        async for chunk in text:
            self.heard.append(chunk)

    def add_done_callback(self, cb):
        self.callbacks.append(cb)

    def interrupt(self):
        self.interrupted = True
        self.task.cancel()

    async def wait_for_playout(self):
        await asyncio.wait([self.task])


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setattr(proactive, "GRACE", 0)
    runtime, _ = make_runtime()
    runtime.state.interaction_mode = "voice"
    runtime.session.stt = object()
    runtime.wake = Mock()
    said = []

    def say(text, **kwargs):
        assert kwargs == {"add_to_chat_ctx": False}  # never in Eurus' history
        said.append(Speech(text))
        return said[-1]

    runtime.session.say = say
    voice = register_acp(SimpleNamespace(register_rpc_method=Mock()), make_room(), runtime)
    participant = SimpleNamespace(register_rpc_method=Mock(), set_attributes=AsyncMock())
    external = X.register(participant, runtime, voice)
    handler = participant.register_rpc_method.call_args.args[1]

    async def call(op, client="c1", **args):
        return json.loads(await handler(rpc({"op": op, "client": client, **args})))

    return SimpleNamespace(
        runtime=runtime, voice=voice, external=external, call=call, said=said, room=participant
    )


async def settle():
    for _ in range(20):
        await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_it_speaks_the_first_line_while_the_rest_is_being_written(world):
    await world.call("open", name="Claude Code")
    await world.call("say", text="Primera frase.\n", final=False)
    await settle()
    assert world.said[0].heard == ["Primera frase.\n"] and not world.said[0].task.done()
    await world.call("say", text="```\ncódigo\n", final=False)
    await world.call("say", text="más\n```\n| a | b |\nÚltima.", final=True)
    await settle()
    assert world.said[0].heard == ["Primera frase.\n", "Última."] and world.said[0].task.done()
    assert len(world.said) == 1 and world.runtime.proactive.entries == []
    world.runtime.wake.set_awake.assert_not_called()


@pytest.mark.asyncio
async def test_an_interruption_drops_the_rest_and_the_words_reach_the_agent(world):
    await world.call("open")
    await world.call("say", text="Uno.\n", final=False)
    await settle()
    world.said[0].interrupt()
    await settle()
    late = await world.call("say", text="Dos.\n", final=False)
    assert late == {"ok": False, "code": "interrupted"} and len(world.said) == 1
    await world.external.heard("espera")
    assert (await world.call("listen", wait=0))["text"] == "espera"
    await world.call("say", text="Vale.\n", final=True)
    await settle()
    assert world.said[-1].heard == ["Vale.\n"]


@pytest.mark.asyncio
async def test_what_is_said_while_it_works_waits_like_in_a_busy_session(world):
    await world.call("open")
    await world.external.heard("añade tests")
    await world.external.heard("sin integración")
    await settle()
    assert world.said == []  # no fixed "busy": the agent answers once it reads it
    assert (await world.call("say", text="Lo de antes."))["code"] == "interrupted"
    text = (await world.call("listen", wait=0))["text"]
    assert "1. añade tests\n2. sin integración" in text
    assert (await world.call("listen", wait=0))["code"] == "silence"


@pytest.mark.asyncio
async def test_listening_holds_the_notices_of_eurus_until_the_answer(world):
    await world.call("open")
    listening = asyncio.create_task(world.call("listen", wait=5))
    await settle()
    queue = world.runtime.proactive
    await queue.post(Entry("specs", "done", "k", "lista"))
    await settle()
    world.runtime.session.generate_reply.assert_not_called()
    await world.external.heard("sí")
    assert (await listening)["text"] == "sí" and world.said == []
    await asyncio.sleep(0.1)
    world.runtime.session.generate_reply.assert_called_once()


@pytest.mark.asyncio
async def test_one_agent_at_a_time_and_only_where_there_is_voice(world):
    assert (await world.call("say", text="x"))["code"] == "closed"
    assert (await world.call("open"))["code"] == "open"
    assert (await world.call("open", client="c2"))["code"] == "busy"
    assert (await world.call("say", client="c2", text="x"))["code"] == "closed"
    world.external.blocked = lambda: "mic_muted"
    assert (await world.call("listen", wait=5))["code"] == "mic_muted"
    await world.call("close")
    assert world.room.set_attributes.await_args.args[0] == {X.ATTRIBUTE: "", X.STATE_ATTRIBUTE: ""}
    world.runtime.state.interaction_mode = "text"
    assert (await world.call("open", client="c2"))["code"] == "text_mode"


@pytest.mark.asyncio
async def test_an_agent_that_disappears_gives_the_voice_back(world, monkeypatch):
    monkeypatch.setattr(X, "LEASE", 0.01)
    await world.call("open")
    await asyncio.sleep(0.05)
    assert world.external.holder is None and not world.external.takes("hola")


@pytest.mark.asyncio
async def test_asleep_the_turn_goes_to_the_agent_unless_it_names_eurus(world):
    await world.call("open")
    agent = EurusVoiceAgent()
    agent.enable_wake(WakeState())
    agent.external = world.external
    turn = llm.ChatMessage(role="user", content=["revisa el login"])
    with pytest.raises(StopResponse):
        await agent.on_user_turn_completed(None, turn)
    assert agent.wake.state == ASLEEP
    assert (await world.call("listen", wait=0))["text"] == "revisa el login"
    assert not world.external.takes("Eurus, ¿qué hora es?")


@pytest.mark.asyncio
async def test_a_permission_not_asked_yet_does_not_take_the_users_words(world):
    await world.call("open")
    pending = SimpleNamespace(asked=False, spoken=False, future=asyncio.Future())
    world.voice.pending["p"] = pending
    assert world.external.takes("sí")
    pending.asked = True  # Eurus just asked it aloud: the answer is for it
    assert not world.external.takes("sí")


@pytest.mark.asyncio
async def test_what_is_said_to_the_agent_does_not_count_as_a_turn_with_eurus(world):
    event = SimpleNamespace(is_final=True, transcript="sí, hazlo")
    await world.call("open")
    world.voice._on_transcript(event)
    assert world.voice._user_turns == 0
    await world.call("close")
    world.voice._on_transcript(event)
    assert world.voice._user_turns == 1


@pytest.mark.asyncio
async def test_the_phrase_cut_by_the_end_of_voice_mode_reaches_nobody(world):
    await world.call("open")
    world.runtime.session.user_state = "speaking"
    await world.call("close")
    assert world.external.takes("y otra cosa")
    await world.external.heard("y otra cosa")
    assert not world.external.takes("hola")


@pytest.mark.asyncio
async def test_with_the_real_sdk_the_brain_never_runs_for_the_agents_turns(world, monkeypatch):
    """Preemptive reply, end of turn and speech go through LiveKit's own activity."""
    from livekit.agents import AgentSession
    from livekit.agents.voice import audio_recognition as R
    from livekit.agents.voice import io

    from eurus.adapters.livekit.session import gate_preemptive_generation
    from eurus.application.state import ConversationState

    gate_preemptive_generation()
    prompts = []

    class Brain(llm.LLM):
        def chat(self, *, chat_ctx, **kwargs):
            prompts.append(chat_ctx.items[-1].text_content)
            raise RuntimeError("the brain was called")

    agent = EurusVoiceAgent()
    agent.conversation = ConversationState()
    agent.enable_wake(WakeState())
    agent.wake.classify = AsyncMock(side_effect=AssertionError("the wake model was called"))
    agent.wake.set_awake(True)  # the worst case: awake, Eurus answers everything it takes
    session = AgentSession(llm=Brain())
    await session.start(agent)
    world.runtime.session, world.runtime.agent = session, agent
    monkeypatch.setattr(type(session), "stt", SimpleNamespace(metrics_metadata={}))
    agent.external = world.external
    activity = session._activity
    written = []

    class Transcript(io.TextOutput):
        async def capture_text(self, text):
            written.append(text)

        def flush(self):
            pass

    session.output.transcription = Transcript(label="client", next_in_chain=None)

    async def user_says(text):
        activity.on_preemptive_generation(R._PreemptiveGenerationInfo(text, 0.9, None))
        metrics = R._compute_end_of_turn_metrics(
            speech_start_time=None, last_speaking_time=None, last_final_transcript_time=None, now=0
        )
        await activity._user_turn_completed_task(None, R._EndOfTurnInfo(False, text, 0.9, metrics))
        await asyncio.sleep(0.05)

    try:
        assert (await world.call("open"))["code"] == "open"
        before = [i.id for i in agent.chat_ctx.items]
        waiting = asyncio.create_task(world.call("listen", wait=5))
        await settle()
        await user_says("revisa el login")
        assert (await waiting)["text"] == "revisa el login"
        await user_says("y añade tests")  # while the agent works: it waits for the next listen
        assert (await world.call("take"))["text"] == "y añade tests"
        await world.call("say", text="Hecho.\n", final=True)
        await asyncio.sleep(0.05)
        assert prompts == [] and [i.id for i in agent.chat_ctx.items] == before
        assert "".join(written) == ""  # nor do its words show as Eurus' transcript
        await session.say("Soy Eurus.", add_to_chat_ctx=False)
        assert "".join(written) == "Soy Eurus."
        await world.call("close")
        await user_says("hola")  # the control: without the agent, the brain does run
        assert prompts and prompts[0] == "hola"
    finally:
        await session.aclose()


@pytest.mark.asyncio
async def test_the_client_sees_whether_it_works_speaks_or_listens(world):
    def shown():
        return [c.args[0][X.STATE_ATTRIBUTE] for c in world.room.set_attributes.await_args_list]

    await world.call("open", name="Claude Code")
    await world.call("say", text="Hola.\n", final=False)
    await settle()
    assert shown() == ["working", "speaking"]
    listening = asyncio.create_task(world.call("listen", wait=5))  # it closes the message
    await settle()
    await world.external.heard("sí")
    await listening
    await settle()
    assert shown() == ["working", "speaking", "listening", "working"]
    assert world.room.set_attributes.await_args.args[0][X.ATTRIBUTE] == "Claude Code"


@pytest.mark.asyncio
async def test_what_is_said_during_the_work_is_told_at_once_and_goes_to_the_agent(world):
    await world.call("open")
    watching = asyncio.create_task(world.call("watch", wait=5))
    await settle()
    await world.external.heard("arrête, c'est faux")
    assert await watching == {"ok": True, "code": "said", "text": "arrête, c'est faux"}
    assert (await world.call("watch", wait=0))["code"] == "open"  # told once
    assert (await world.call("take"))["text"] == "arrête, c'est faux"
    assert (await world.call("take"))["code"] == "silence"
    await world.call("say", text="Paré.", final=True)
    await settle()
    assert world.said[-1].heard == ["Paré."]


@pytest.mark.asyncio
async def test_the_brains_model_judges_whether_the_words_cut_the_command(world, monkeypatch):
    from eurus.adapters.livekit import factory
    from eurus.adapters.livekit.voice_judge import VoiceJudge

    built, answers = [], ["STOP", "GO"]

    class Stream:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            pass

        async def __aiter__(self):
            if not answers:
                raise RuntimeError("the provider is down")
            yield SimpleNamespace(delta=SimpleNamespace(content=answers.pop(0)))

    async def build(provider, model, options, *, effort=None):
        built.append((provider, model))
        return SimpleNamespace(chat=lambda **kwargs: Stream(), aclose=AsyncMock())

    monkeypatch.setattr(factory, "build_llm", build)
    world.external.judge = VoiceJudge({"llm_provider": "openrouter", "llm_model": "x/y"})
    await world.call("open")
    assert (await world.call("judge", text="arrête", command="rm -r x"))["code"] == "cut"
    assert (await world.call("judge", text="et après, l'heure", command="ls"))["code"] == "keep"
    assert (await world.call("judge", text="para", command="ls"))["code"] == "keep"  # no verdict
    assert built == [("openrouter", "x/y")]


class Brain:
    """The judge's model: answers in order; `None` stays thinking."""

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []
        self.warm = self.close = AsyncMock()
        self.cancel = Mock()

    async def ask(self, message):
        self.asked.append(message)
        answer = self.answers.pop(0)
        return await asyncio.Future() if answer is None else answer


async def permission(world, **args):
    base = {"id": "p1", "tool": "Bash", "input": "rm -r build", "wait": 0.01}
    return await world.call("permission", **{**base, **args})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("said", "verdicts", "result"),
    [
        (["sí"], ["YES"], {"ok": True, "code": "allow"}),
        (["usa otra carpeta"], ["NO"], {"ok": True, "code": "deny", "text": "usa otra carpeta"}),
        # the second phrase cancels the reading of the first; the last one rules
        (
            ["sí", "no, espera"],
            [None, "NO"],
            {"ok": True, "code": "deny", "text": "sí\nno, espera"},
        ),
    ],
)
async def test_a_permission_is_asked_aloud_and_the_user_answers(world, said, verdicts, result):
    world.external.judge = Brain("¿Borro la carpeta?", *verdicts)
    await world.call("open")
    assert (await permission(world))["code"] == "asking"
    await settle()
    assert world.said[0].heard == ["¿Borro la carpeta?"]
    assert "rm -r build" in world.external.judge.asked[0]
    for text in said:
        await world.external.heard(text)
        await settle()
    assert world.external.judge.asked[-1].endswith("\n".join(said))
    assert await permission(world) == result
    assert (await world.call("take"))["code"] == "silence"  # it went with the answer
    assert not world.external.listening and world.external.approval is None


@pytest.mark.asyncio
async def test_nothing_approves_a_permission_not_heard_yet_or_without_a_verdict(world):
    world.external.judge = Brain(None)
    await world.call("open")
    await permission(world)
    await world.external.heard("sí")  # the question is still being written
    assert (await world.call("take"))["text"] == "sí"
    world.external._end_approval()
    world.external.judge = Brain("¿Lo hago?", "", "OTHER", "YES")
    await permission(world, id="p2")
    await settle()
    for text in ("sí", "pásame la sal"):  # no verdict in time; not about it
        await world.external.heard(text)
        await settle()
        assert (await permission(world, id="p2"))["code"] == "asking"
    assert "pásame la sal" in (await world.call("take"))["text"]
    await world.external.heard("vale")
    await settle()
    assert (await permission(world, id="p2"))["code"] == "allow"


@pytest.mark.asyncio
async def test_what_only_the_terminal_can_answer_is_announced(world):
    world.external.judge = Brain("Hay una pregunta en la terminal.", "")
    await world.call("open")
    assert (await permission(world, tool="AskUserQuestion"))["code"] == "terminal"
    await settle()
    assert world.said[0].heard == ["Hay una pregunta en la terminal."]
    # the model wrote nothing: the user is told anyway
    assert (await permission(world, id="p2"))["code"] == "terminal"
    await settle()
    assert world.said[1].heard == [X.FALLBACK_PENDING]


@pytest.mark.asyncio
async def test_answered_in_the_terminal_it_stops_asking(world, monkeypatch):
    monkeypatch.setattr(X, "POLL_GAP", 0.01)
    world.external.judge = Brain("¿Lo hago?")
    await world.call("open")
    await permission(world)
    await settle()
    await asyncio.sleep(0.05)  # no more polls
    assert world.external.approval is None
    await world.external.heard("añade tests")
    assert (await world.call("take"))["text"] == "añade tests"


@pytest.mark.asyncio
async def test_a_newer_question_takes_the_place_of_the_one_before(monkeypatch):
    from eurus.adapters.livekit.voice_judge import VoiceJudge

    judge, first = VoiceJudge({}), asyncio.Future()

    async def answer(message):
        return "STOP" if "two" in message else await first

    monkeypatch.setattr(judge, "_ask", answer)
    one = asyncio.create_task(judge.cuts("one", "ls"))
    await settle()
    assert await judge.cuts("one\ntwo", "ls") is True
    assert await one is False and first.cancelled()


def test_the_marks_of_criteria_are_never_read_aloud():
    from eurus.adapters.livekit.speech_stream import Speakable

    text = "Listo el login.\nCriterio 1: hecho\n**Criterio 2: hecho**\nCriterios claros.\nSigo."
    for size in (1, 7, len(text)):
        speakable = Speakable()
        said = "".join(speakable.feed(text[i : i + size]) for i in range(0, len(text), size))
        assert said == "Listo el login.\nCriterios claros.\nSigo."
