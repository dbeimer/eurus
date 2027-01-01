import asyncio
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from livekit.agents import Agent, AgentSession
from livekit.agents.utils import http_context
from livekit.plugins import openai

from eurus.adapters.livekit.backend import LiveKitBackend
from eurus.adapters.livekit.session import SessionRuntime
from eurus.application.events import RuntimeEvent
from eurus.application.state import ConversationState


def test_runtime_imports_without_loading_eurus_presentations_or_local_audio():
    # A fresh interpreter also catches imports hidden by pytest's shared module cache.
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import importlib.abc
import sys

class BlockPresentation(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.startswith(('eurus.presentation', 'eurus.console_')):
            raise AssertionError('runtime imports presentation: ' + fullname)
        if fullname == 'eurus.adapters.audio.local':
            raise AssertionError('local device adapter must be optional')

sys.meta_path.insert(0, BlockPresentation())
from eurus.adapters.livekit.session import SessionRuntime
from eurus.application.state import ConversationState
assert not any(name.startswith('eurus.presentation') for name in sys.modules)
state = ConversationState(interaction_mode='text')
assert not hasattr(state, 'render') and not hasattr(state, 'show_logs')
""",
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.asyncio
async def test_headless_runtime_submits_resets_and_closes_without_view_or_devices():
    contexts = []

    class TextAgent(Agent):
        async def llm_node(self, chat_ctx, tools, model_settings):
            contexts.append(chat_ctx.copy())
            yield "headless answer"

    state = ConversationState(interaction_mode="text")
    session = AgentSession(llm=openai.LLM(api_key="unused"))
    runtime = SessionRuntime(session, state)
    listeners = len(runtime.bus._subscriptions)
    try:
        async with http_context.open():
            await runtime.start(TextAgent(instructions="identity"))
            assert session.input.audio is None and session.output.audio is None
            assert not session.input.audio_enabled and not session.output.audio_enabled
            assert len(runtime.bus._subscriptions) == listeners + 1
            assert not contexts  # runtime does not generate a greeting
            assert runtime.interaction.submit("old topic")
            await asyncio.wait_for(runtime.interaction.reply_task, 3)
            assert ("user", "old topic") in state.messages
            assert ("assistant", "headless answer") in state.messages
            assert runtime.interaction.launch("reset")
            await asyncio.wait_for(runtime.interaction.task, 3)
            assert not runtime.interaction.reset_failed, state.result.detail
            assert not state.messages and not hasattr(state, "draft")
            assert not session.input.audio_enabled and not session.output.audio_enabled
            assert runtime.interaction.submit("new topic")
            await asyncio.wait_for(runtime.interaction.reply_task, 3)
            texts = [i.text_content for i in contexts[-1].items if i.type == "message"]
            assert "new topic" in texts and "old topic" not in texts
            await runtime.aclose()
            assert runtime.stopped.is_set()
            assert len(runtime.bus._subscriptions) == listeners
            await runtime.aclose()  # closure is safe for error/finally paths
    finally:
        await runtime.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("muted", [False, True])
async def test_modes_gate_session_audio_without_local_device_adapter(muted):
    from eurus.application.conversation import InteractionController

    state = ConversationState(state="listening", muted=muted)
    session = AgentSession(llm=openai.LLM(api_key="unused"))
    session.interrupt = AsyncMock()
    session.clear_user_turn = Mock()
    controller = InteractionController(state, LiveKitBackend(session))
    try:
        assert controller.set_mode("text")
        await controller.task
        assert state.interaction_mode == "text"
        assert not session.input.audio_enabled and not session.output.audio_enabled
        assert controller.set_mode("voice")
        await controller.task
        assert state.interaction_mode == "voice"
        assert session.input.audio_enabled == (not muted)
        assert session.output.audio_enabled
        assert state.muted == muted
        assert not controller.set_mode("voice")
        assert controller.task.done()
        assert controller.toggle_mute() == (not muted)
        assert session.input.audio_enabled == muted
        assert controller.set_mode("text")
        await controller.task
        controller.toggle_mute()
        assert not session.input.audio_enabled
    finally:
        await controller.aclose()
        await session.aclose()


@pytest.mark.asyncio
async def test_runtime_start_failure_unsubscribes_and_removes_callbacks():
    session = Mock(start=AsyncMock(side_effect=RuntimeError("startup failed")), aclose=AsyncMock())
    state = ConversationState()
    runtime = SessionRuntime(session, state)
    listeners = len(runtime.bus._subscriptions)
    try:
        with pytest.raises(RuntimeError, match="startup failed"):
            await runtime.start(Mock())
    finally:
        await runtime.aclose()
    assert len(runtime.bus._subscriptions) == listeners
    assert session.off.call_count == 9
    session.aclose.assert_awaited_once()


@pytest.mark.asyncio
async def test_runtime_handles_errors_and_guards_late_events_during_reset():
    callbacks = {}
    session = Mock(start=AsyncMock(), aclose=AsyncMock())

    def register(name):
        def bind(callback):
            callbacks[name] = callback

        return bind

    session.on = register
    state = ConversationState()
    runtime = SessionRuntime(session, state)
    try:
        await runtime.start(Mock())
        state.phase = "resetting"
        state.partial = "preserved"
        callbacks["conversation_item_added"](
            SimpleNamespace(item=SimpleNamespace(role="user", text_content="late"))
        )
        callbacks["agent_state_changed"](SimpleNamespace(new_state="speaking"))
        callbacks["function_tools_executed"](
            SimpleNamespace(
                function_calls=[SimpleNamespace(name="old")],
                function_call_outputs=[SimpleNamespace(output="old output")],
            )
        )
        await state.on_event(RuntimeEvent("TOOL_RESULT", {"result": "late"}))
        assert not state.messages and not state.activity
        assert state.partial == "preserved" and state.state == "connecting"
        callbacks["error"](SimpleNamespace(error=SimpleNamespace(recoverable=True)))
        assert not runtime.stopped.is_set()
        session.say = Mock(return_value=SimpleNamespace(wait_for_playout=AsyncMock()))
        callbacks["error"](
            SimpleNamespace(
                error=SimpleNamespace(recoverable=False, error="Connection error. (usage limit)")
            )
        )
        assert state.state == "error"
        await asyncio.sleep(0)
        assert "límite" in session.say.call_args.args[0]
        # One failure keeps the session and its conversation: the user just tries again.
        assert not runtime.stopped.is_set() and not runtime.interaction.closed
        callbacks["agent_state_changed"](SimpleNamespace(new_state="listening"))
        assert state.error  # shown as failed until the next turn starts
        state.phase = "ready"
        callbacks["agent_state_changed"](SimpleNamespace(new_state="thinking"))
        assert not state.error
        callbacks["close"](SimpleNamespace(reason="error"))  # LiveKit gave up after several
        assert state.state == "error" and runtime.stopped.is_set()
    finally:
        await runtime.aclose()


@pytest.mark.asyncio
async def test_turn_latency_is_logged_once_per_turn_without_content():
    from loguru import logger

    callbacks = {}
    session = Mock(start=AsyncMock(), aclose=AsyncMock())
    session.stt.provider, session.llm.provider, session.tts.provider = "wlk", "oauth", "phonon"

    def register(name):
        def bind(callback):
            callbacks[name] = callback

        return bind

    session.on = register
    lines = []
    sink = logger.add(lambda message: lines.append(str(message)), level="INFO")
    runtime = SessionRuntime(session, ConversationState())
    try:
        await runtime.start(Mock())
        metric = callbacks["metrics_collected"]

        def emit(**fields):
            metric(SimpleNamespace(metrics=SimpleNamespace(**fields)))

        emit(type="eot_inference_metrics", speech_id="a", detection_delay=0.12)
        emit(
            type="eou_metrics", speech_id="a", end_of_utterance_delay=0.55, transcription_delay=0.2
        )
        emit(
            type="llm_metrics",
            speech_id="a",
            ttft=0.4,
            label="hola transcript",
            prompt_tokens=3000,
            prompt_cached_tokens=2500,
        )
        emit(type="llm_metrics", speech_id="a", ttft=9.0)
        emit(type="tts_metrics", speech_id="a", ttfb=0.1)
        emit(type="tts_metrics", speech_id="a", ttfb=0.1)
        emit(type="eou_metrics", speech_id="b", end_of_utterance_delay=0.5, transcription_delay=-1)
        emit(type="vad_metrics", speech_id=None)
        emit(type="eou_metrics", speech_id="c", end_of_utterance_delay=0.3, transcription_delay=0.3)
    finally:
        logger.remove(sink)
        await runtime.aclose()
    latency = [line for line in lines if "Turn latency" in line]
    assert len(latency) == 2
    assert (
        "speech=a eou_ms=550 stt_ms=200 eot_ms=120 ttft_ms=400 ttfb_ms=100 "
        "cached_tokens=2500/3000 stt=wlk llm=oauth tts=phonon"
    ) in latency[0]
    assert "speech=b eou_ms=500 stt_ms=- eot_ms=- ttft_ms=- ttfb_ms=-" in latency[1]
    assert "transcript" not in latency[0]


@pytest.mark.asyncio
async def test_microphone_closes_while_speaking_and_reopens_when_listening():
    callbacks = {}
    session = Mock(start=AsyncMock(), aclose=AsyncMock())

    def register(name):
        def bind(callback):
            callbacks[name] = callback

        return bind

    session.on = register
    state = ConversationState()
    runtime = SessionRuntime(session, state, audio=Mock())
    try:
        await runtime.start(Mock())
        gate = session.input.set_audio_enabled
        gate.reset_mock()
        callbacks["agent_state_changed"](SimpleNamespace(new_state="speaking"))
        gate.assert_called_once_with(False)
        assert state.mic_open is False
        callbacks["agent_state_changed"](SimpleNamespace(new_state="listening"))
        assert gate.call_args_list[-1].args == (True,)
        assert state.mic_open is True
        state.muted = True
        callbacks["agent_state_changed"](SimpleNamespace(new_state="speaking"))
        callbacks["agent_state_changed"](SimpleNamespace(new_state="listening"))
        assert gate.call_args_list[-1].args == (False,)
        state.muted = False
        state.interaction_mode = "text"
        callbacks["agent_state_changed"](SimpleNamespace(new_state="listening"))
        assert gate.call_args_list[-1].args == (False,)
        gate.reset_mock()
        callbacks["agent_state_changed"](SimpleNamespace(new_state="thinking"))
        gate.assert_not_called()
    finally:
        await runtime.aclose()


@pytest.mark.asyncio
async def test_a_found_tool_shows_as_itself_and_listening_stops_saying_it():
    callbacks = {}
    session = Mock(start=AsyncMock(), aclose=AsyncMock())
    session.on = lambda name: lambda callback: callbacks.__setitem__(name, callback)
    state = ConversationState()
    runtime = SessionRuntime(session, state)
    try:
        await runtime.start(Mock())
        arguments = '{"name": "terminal", "arguments": {}}'
        call = SimpleNamespace(call_id="c1", name="tool_call", arguments=arguments)
        update = SimpleNamespace(type="tool_call_started", function_call=call)
        callbacks["tool_execution_updated"](SimpleNamespace(update=update))
        assert state.running_tools == {"c1": "terminal"}
        state.doing = "Buscando"
        callbacks["agent_state_changed"](SimpleNamespace(new_state="thinking"))
        assert state.doing == "Buscando"
        callbacks["agent_state_changed"](SimpleNamespace(new_state="listening"))
        assert state.doing == ""
    finally:
        await runtime.aclose()


@pytest.mark.asyncio
async def test_room_clients_keep_the_microphone_open_while_speaking():
    callbacks = {}
    session = Mock(start=AsyncMock(), aclose=AsyncMock())
    session.on = lambda name: lambda callback: callbacks.__setitem__(name, callback)
    state = ConversationState()
    runtime = SessionRuntime(session, state)  # no local audio: a LiveKit room client
    try:
        await runtime.start(Mock())
        session.input.set_audio_enabled.reset_mock()
        callbacks["agent_state_changed"](SimpleNamespace(new_state="speaking"))
        session.input.set_audio_enabled.assert_not_called()
        assert state.mic_open is True
    finally:
        await runtime.aclose()


@pytest.mark.asyncio
async def test_look_at_screen_path_reaches_model_context_but_not_logs_or_activity(tmp_path):
    import json

    from livekit.agents import llm
    from loguru import logger
    from PIL import Image

    from eurus.agent.agent import EurusVoiceAgent

    Image.new("RGB", (8, 8), "blue").save(tmp_path / "pic.png")
    contexts = []

    class ImageAgent(EurusVoiceAgent):
        async def llm_node(self, chat_ctx, tools, model_settings):
            contexts.append(chat_ctx.copy())
            if any(item.type == "function_call_output" for item in chat_ctx.items):
                yield "it is blue"
            else:
                yield llm.ChatChunk(
                    id="r1",
                    delta=llm.ChoiceDelta(
                        tool_calls=[
                            llm.FunctionToolCall(
                                name="look_at_screen",
                                call_id="c1",
                                arguments=json.dumps({"path": str(tmp_path / "pic.png")}),
                            )
                        ]
                    ),
                )

    logs = []
    sink = logger.add(lambda message: logs.append(str(message)), level="DEBUG")
    state = ConversationState(interaction_mode="text")
    session = AgentSession(llm=openai.LLM(api_key="unused"))
    runtime = SessionRuntime(session, state)
    files = {"roots": [str(tmp_path)], "max_file_mb": 20, "max_image_side": 100}
    try:
        async with http_context.open():
            await runtime.start(ImageAgent(files=files))
            assert runtime.interaction.submit("what is in pic.png?")
            await asyncio.wait_for(runtime.interaction.reply_task, 3)
    finally:
        logger.remove(sink)
        await runtime.aclose()

    final = contexts[-1]
    images = [
        c
        for item in final.items
        if item.type == "message"
        for c in item.content
        if isinstance(c, llm.ImageContent)
    ]
    assert len(images) == 1
    types = [item.type for item in final.items]
    assert "function_call" in types and "function_call_output" in types
    payload = images[0].image.split(",", 1)[1]
    assert not any(payload in line or "base64," in line for line in logs)
    assert not any(payload in str(event.payload) for event in state.activity)
    assert any("pic.png" in str(event.payload) for event in state.activity)


async def _reset_runtime(hook=None, fail=False):
    callbacks = {}
    session = Mock(start=AsyncMock(), aclose=AsyncMock(), interrupt=AsyncMock())
    session.on = lambda name: lambda callback: callbacks.__setitem__(name, callback)
    state = ConversationState()
    runtime = SessionRuntime(session, state)
    runtime.on_reset = hook
    runtime.interaction.session = Mock(
        set_input_audio=Mock(),
        set_output_audio=Mock(),
        clear_user_turn=Mock(),
        interrupt=AsyncMock(),
        reset=AsyncMock(side_effect=RuntimeError("boom") if fail else None),
        audio_policy=Mock(),
    )
    await runtime.start(Mock())
    return runtime, state, callbacks


@pytest.mark.asyncio
async def test_model_reset_runs_after_the_reply_through_the_rpc_hook():
    order = []

    async def hook():
        order.append("hook")

    runtime, state, cb = await _reset_runtime(hook)
    try:
        state.message("user", "hola")
        state.interaction_mode = "voice"
        state.reset_requested = True
        for busy in ("thinking", "speaking"):  # tools and the reply still running
            cb["agent_state_changed"](SimpleNamespace(new_state=busy))
        await asyncio.sleep(0)
        assert not order and state.messages  # nothing yet
        cb["agent_state_changed"](SimpleNamespace(new_state="listening"))
        await asyncio.wait_for(_wait_task(runtime), 3)
        assert order == ["hook"] and not state.messages and not state.reset_requested
        assert state.interaction_mode == "voice" and state.phase == "ready"
        assert not runtime.session.generate_reply.called  # no automatic greeting
    finally:
        await runtime.aclose()


async def _wait_task(runtime):
    while runtime.interaction.task is None:
        await asyncio.sleep(0)
    await runtime.interaction.task


@pytest.mark.asyncio
async def test_failed_model_reset_blocks_without_retry():
    runtime, state, cb = await _reset_runtime(fail=True)
    try:
        state.message("user", "hola")
        state.reset_requested = True
        cb["agent_state_changed"](SimpleNamespace(new_state="listening"))
        await asyncio.wait_for(_wait_task(runtime), 3)
        assert runtime.interaction.reset_failed and list(state.messages) == [("user", "hola")]
        cb["agent_state_changed"](SimpleNamespace(new_state="listening"))
        await asyncio.sleep(0.01)
        assert runtime.interaction.session.reset.await_count == 1
    finally:
        await runtime.aclose()


@pytest.mark.asyncio
async def test_context_tokens_follow_the_last_model_call_and_reset_to_zero():
    callbacks = {}
    session = Mock(start=AsyncMock(), aclose=AsyncMock())
    session.on = lambda name: lambda callback: callbacks.setdefault(name, callback)
    state = ConversationState(context_window=10000)
    runtime = SessionRuntime(session, state)
    try:
        await runtime.start(Mock())

        def emit(**fields):
            callbacks["metrics_collected"](SimpleNamespace(metrics=SimpleNamespace(**fields)))

        emit(type="llm_metrics", speech_id="a", ttft=0.1, prompt_tokens=4000)
        emit(type="tts_metrics", speech_id="a", ttfb=0.1)  # turn logged; tool call follows
        emit(type="llm_metrics", speech_id="a", ttft=0.1, prompt_tokens=4600)
        assert state.context_tokens == 4600 and state.context_used == 0.46
        emit(type="llm_metrics", speech_id="b", ttft=0.1)  # provider without token counts
        assert state.context_tokens == 4600
        emit(type="realtime_model_metrics", speech_id=None, input_tokens=9000)
        assert state.context_used == 0.9
        state.context_tokens = 50000
        assert state.context_used == 1.0
        state.clear_conversation()
        assert state.context_tokens == 0 and state.context_used == 0.0
    finally:
        await runtime.aclose()
    assert ConversationState().context_used == 0.0


@pytest.mark.asyncio
async def test_worker_publishes_context_attributes_only_when_they_change():
    from eurus.bootstrap.worker import _publish_context

    participant = SimpleNamespace(set_attributes=AsyncMock())
    state = ConversationState(context_window=200000, context_tokens=74000)
    task = asyncio.create_task(_publish_context(participant, state, interval=0.01))
    await asyncio.sleep(0.05)
    participant.set_attributes.assert_awaited_once_with(
        {
            "eurus.context.used": "0.37",
            "eurus.context.size": "200000",
            "eurus.context.tokens": "74000",
            "eurus.tool": "",
            "eurus.failed": "",
        }
    )
    state.clear_conversation()
    await asyncio.sleep(0.05)
    task.cancel()
    assert participant.set_attributes.await_count == 2
    assert participant.set_attributes.await_args.args[0]["eurus.context.used"] == "0.00"


@pytest.mark.asyncio
async def test_worker_publishes_the_running_tools():
    from eurus.bootstrap.worker import _publish_context

    participant = SimpleNamespace(set_attributes=AsyncMock())
    state = ConversationState(running_tools={"c1": "terminal", "c2": "terminal"})
    task = asyncio.create_task(_publish_context(participant, state, interval=0.01))
    await asyncio.sleep(0.05)
    assert participant.set_attributes.await_args.args[0]["eurus.tool"] == "Usando terminal"
    state.doing = "Leyendo a.py"  # the ACP brain's own tool wins
    await asyncio.sleep(0.05)
    assert participant.set_attributes.await_args.args[0]["eurus.tool"] == "Leyendo a.py"
    state.doing = ""
    state.running_tools.clear()
    await asyncio.sleep(0.05)
    task.cancel()
    assert participant.set_attributes.await_args.args[0]["eurus.tool"] == ""


@pytest.mark.asyncio
async def test_worker_keeps_publishing_after_a_failed_attribute_write():
    from eurus.bootstrap.worker import _publish_context

    failing_once = AsyncMock(side_effect=[RuntimeError("down"), None])
    participant = SimpleNamespace(set_attributes=failing_once)
    state = ConversationState(context_window=200000, context_tokens=74000)
    task = asyncio.create_task(_publish_context(participant, state, interval=0.01))
    await asyncio.sleep(0.05)
    task.cancel()
    assert participant.set_attributes.await_count == 2


@pytest.mark.asyncio
async def test_closing_with_an_active_reading_leaves_no_tasks_or_errors():
    from livekit.agents.voice import io
    from loguru import logger

    from eurus.tools.reading_tool import Reader, Source

    class Speech:
        options = {"segment_chars": 120}

        async def read_audio(self, text):
            while True:
                yield b"\x01\x00" * 1920

    class Sink(io.AudioOutput):
        def __init__(self):
            capabilities = io.AudioOutputCapabilities(pause=False)
            super().__init__(label="sink", capabilities=capabilities, sample_rate=24000)

        async def capture_frame(self, frame):
            await super().capture_frame(frame)

        def flush(self):
            super().flush()
            self.on_playback_finished(playback_position=0, interrupted=True)

        def clear_buffer(self):
            pass

    session = AgentSession()
    session.output.audio = Sink()
    runtime = SessionRuntime(session, ConversationState(interaction_mode="voice"))
    opts = {"max_file_mb": 5, "lead_seconds": 0.05, "resume_delay_seconds": 9, "auto_resume": True}
    runtime.reader = reader = Reader(session, opts)
    reader._tts = lambda: Speech()
    errors = []
    sink = logger.add(errors.append, level="ERROR")
    try:
        await runtime.start(Agent(instructions=""))
        await reader.start(Source("libro.md", "Una frase que no acaba nunca."))
        task = reader._task
        await asyncio.sleep(0.2)
        assert not task.done() and reader.state == "reading"
        await runtime.aclose()
        assert task.done() and reader.state == "idle" and reader._task is None
        assert not errors
    finally:
        logger.remove(sink)


# ─── Chained turn after `tool_context enable` (add-tool-contexts, design D6) ─────────


def _call(name: str, call_id: str, arguments: str = "{}"):
    from livekit.agents import llm

    return llm.ChatChunk(
        id="chunk",
        delta=llm.ChoiceDelta(
            role="assistant",
            tool_calls=[llm.FunctionToolCall(name=name, arguments=arguments, call_id=call_id)],
        ),
    )


def _scripted_eurus(script):
    from collections import deque

    from livekit.agents import llm

    from eurus.agent.agent import EurusVoiceAgent
    from eurus.tools.reading_tool import Reader

    class StubReader(Reader):
        def __init__(self):
            voice = SimpleNamespace(read_audio=None)
            output = SimpleNamespace(audio=object(), audio_enabled=True)
            opts = {"max_file_mb": 5, "lead_seconds": 1, "resume_delay_seconds": 1}
            super().__init__(SimpleNamespace(tts=voice, output=output), opts | {"auto_resume": 1})

        async def _run(self):
            pass

    class ScriptedEurus(EurusVoiceAgent):
        def __init__(self):
            super().__init__(reader=StubReader())
            self.script = deque(script)
            self.seen: list[set[str]] = []

        async def llm_node(self, chat_ctx, tools, model_settings):
            names = set(llm.ToolContext(tools).function_tools)
            self.seen.append(names)
            step = self.script.popleft() if self.script else (lambda n: ["ok"])
            for chunk in step(names):
                yield chunk

    return ScriptedEurus()


async def _settle(predicate, timeout=3.0):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.01)


async def _run_scripted(agent, body):
    session = AgentSession(llm=openai.LLM(api_key="unused"))
    runtime = SessionRuntime(session, ConversationState(interaction_mode="text"))
    try:
        async with http_context.open():
            await runtime.start(agent)
            await body(runtime)
    finally:
        await runtime.aclose()


def _tool_outputs(session, name):
    return [i for i in session.history.items if i.type == "function_call_output" and i.name == name]


@pytest.mark.asyncio
async def test_enable_chains_one_turn_that_can_use_the_new_tool():
    enable = _call("tool_context", "c1", '{"action": "enable", "name": "reading"}')
    agent = _scripted_eurus(
        [
            lambda n: [enable],  # its step's reply is cancelled: the chained turn goes on
            lambda n: [_call("reading", "c2", '{"action": "status"}')] if "reading" in n else ["x"],
            lambda n: ["done"],
        ]
    )

    async def body(runtime):
        assert "reading" not in agent.seen and "reading" not in {t.id for t in agent.tools}
        assert runtime.interaction.submit("read notes.txt aloud")
        await asyncio.wait_for(runtime.interaction.reply_task, 3)
        await _settle(lambda: len(agent.seen) == 3)
        assert "reading" not in agent.seen[0] and "reading" in agent.seen[1]
        outputs = _tool_outputs(runtime.session, "reading")
        assert len(outputs) == 1 and not outputs[0].is_error
        assert not runtime.state.continue_requested

    await _run_scripted(agent, body)


@pytest.mark.asyncio
async def test_two_enables_in_one_turn_chain_a_single_turn_and_none_without_enable():
    reading = _call("tool_context", "c1", '{"action": "enable", "name": "reading"}')
    admin = _call("tool_context", "c2", '{"action": "enable", "name": "admin"}')
    agent = _scripted_eurus([lambda n: [reading, admin], lambda n: ["done"], lambda n: ["ok"]])

    async def body(runtime):
        assert runtime.interaction.submit("do both")
        await asyncio.wait_for(runtime.interaction.reply_task, 3)
        await _settle(lambda: len(agent.seen) == 2)
        await asyncio.sleep(0.3)
        assert len(agent.seen) == 2  # one chained turn, not two
        assert {"reading", "skill_manage"} <= agent.seen[1]
        assert runtime.interaction.submit("plain question")  # a new user turn: no chaining
        await asyncio.wait_for(runtime.interaction.reply_task, 3)
        await asyncio.sleep(0.3)
        assert len(agent.seen) == 3

    await _run_scripted(agent, body)


# ─── Activation from the evaluator in on_tools (add-tool-contexts, design D5) ───────────


def _client_tool(name, reply):
    from livekit.agents import function_tool

    async def invoke(raw_arguments: dict) -> str:
        return reply

    return function_tool(
        invoke, raw_schema={"name": name, "description": "d", "parameters": {"type": "object"}}
    )


@pytest.mark.parametrize(
    ("reply", "expected"),
    [('{"success": true, "session": "s1"}', True), ('{"success": false, "error": "x"}', False)],
)
@pytest.mark.asyncio
async def test_create_session_result_decides_whether_code_tools_follow(reply, expected):
    create = _call("acp_create_session", "c1", '{"cwd": "/p"}')
    send = _call("acp_send", "c2", '{"message": "hi"}')
    agent = _scripted_eurus(
        [
            lambda n: [create],
            lambda n: ["started"],
            lambda n: [send] if "acp_send" in n else ["cannot"],
            lambda n: ["done"],
        ]
    )
    agent.base_tools = [t for t in agent.base_tools if not t.id.startswith("acp_")]  # scripted
    agent.client_tools = [
        _client_tool("acp_create_session", reply),
        _client_tool("acp_send", '{"success": true}'),
    ]

    async def body(runtime):
        await agent.rebuild()
        assert runtime.interaction.submit("open a session")
        await asyncio.wait_for(runtime.interaction.reply_task, 3)
        await _settle(lambda: not runtime.state.transitioning and runtime.state.phase == "ready")
        assert ("code" in agent.registry.active) is expected
        assert runtime.interaction.submit("tell it hi")
        await asyncio.wait_for(runtime.interaction.reply_task, 3)
        assert ("acp_send" in agent.seen[2]) is expected
        assert bool(_tool_outputs(runtime.session, "acp_send")) is expected

    await _run_scripted(agent, body)


# ─── Releases take effect at the turn change (add-tool-contexts, design D7) ──────────────


@pytest.mark.asyncio
async def test_released_context_is_gone_for_the_next_typed_and_spoken_turns():
    from livekit.agents.voice.audio_recognition import _EndOfTurnInfo, _EndOfTurnMetrics

    from eurus.bootstrap import worker

    agent = _scripted_eurus([])
    agent.client_tools = [_client_tool("acp_send", "{}")]

    async def body(runtime):
        await agent.rebuild()
        agent.registry.activate({"code"}, "test")
        await agent.rebuild()
        assert "acp_send" in {t.id for t in agent.tools}
        agent.registry.release({"code"}, "acp_sessions")
        await worker._on_text(runtime, "typed")  # the typed path
        await _settle(lambda: len(agent.seen) == 1)
        assert "acp_send" not in agent.seen[0]
        agent.registry.activate({"code"}, "test")
        await agent.rebuild()
        agent.registry.release({"code"}, "acp_sessions")
        info = _EndOfTurnInfo(  # the spoken path runs on_user_turn_completed
            skip_reply=False,
            new_transcript="spoken",
            transcript_confidence=1.0,
            metrics=_EndOfTurnMetrics(None, None, None, None),
        )
        assert runtime.session._activity.on_end_of_turn(info)
        await _settle(lambda: len(agent.seen) == 2)
        assert "acp_send" not in agent.seen[1]
        assert agent.registry.active == set()

    await _run_scripted(agent, body)


@pytest.mark.asyncio
async def test_a_tool_running_when_its_context_leaves_still_finishes():
    from livekit.agents import function_tool

    finished = asyncio.Event()

    async def slow(raw_arguments: dict) -> str:
        await asyncio.sleep(0.2)
        finished.set()
        return '{"success": true}'

    send = function_tool(slow, raw_schema={"name": "acp_send", "parameters": {"type": "object"}})
    agent = _scripted_eurus([lambda n: [_call("acp_send", "c1")], lambda n: ["done"]])
    agent.base_tools = [t for t in agent.base_tools if not t.id.startswith("acp_")]  # scripted
    agent.client_tools = [send]

    async def body(runtime):
        agent.registry.activate({"code"}, "test")
        await agent.rebuild()
        assert runtime.interaction.submit("send it")
        await asyncio.sleep(0.05)  # the tool is running now
        agent.registry.release({"code"}, "acp_sessions")
        await agent.apply_pending()
        assert "acp_send" not in {t.id for t in agent.tools}
        await asyncio.wait_for(runtime.interaction.reply_task, 3)
        assert finished.is_set() and len(agent.seen) == 2  # its result reached the model

    await _run_scripted(agent, body)


@pytest.mark.asyncio
async def test_acknowledged_tools_after_spoken_text_get_no_second_reply():
    callbacks = {}
    session = Mock(start=AsyncMock(), aclose=AsyncMock())
    session.on = lambda name: lambda callback: callbacks.__setitem__(name, callback)
    runtime = SessionRuntime(session, ConversationState())

    def step(text, *outputs):
        if text is not None:
            callbacks["conversation_item_added"](
                SimpleNamespace(item=SimpleNamespace(role="assistant", text_content=text))
            )
        event = SimpleNamespace(
            function_calls=[SimpleNamespace(name="acp_send", arguments="{}")] * len(outputs),
            function_call_outputs=[SimpleNamespace(output=o, is_error=False) for o in outputs],
            cancel_tool_reply=Mock(),
        )
        callbacks["function_tools_executed"](event)
        return event.cancel_tool_reply.called

    ack = '{"success": true, "queued": true, "session": "acp-1"}'
    try:
        await runtime.start(Mock(registry=None))
        assert step("Le dije a la sesión que ajuste el esquema.", ack)  # said it already
        assert not step(None, ack)  # nothing said yet: "listo, se lo envié" is needed
        assert not step("Lo miro.", ack, "Exit 0:\nleyó 44 campos")  # a result to tell
        assert not step("Se lo envío.", '{"success": false, "error": "busy"}')
        runtime.state.continue_requested = True  # a skill loaded tools: the chained turn sees them
        assert step(None, "Tools loaded for this skill: x.")
    finally:
        await runtime.aclose()
