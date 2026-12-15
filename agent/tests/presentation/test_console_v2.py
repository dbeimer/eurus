import argparse
import asyncio
import contextlib
import io
from io import StringIO
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from rich.console import Console

from eurus import cli
from eurus.application.events import RuntimeEvent
from eurus.presentation.console import app as console_v2
from eurus.presentation.console.view import ConsoleView


def test_cli_routes_console_v2_without_starting_worker(monkeypatch):
    launch = Mock()
    monkeypatch.setattr(console_v2, "main", launch)
    monkeypatch.setattr("sys.argv", ["eurus", "console_v2", "--demo"])
    cli.main()
    launch.assert_called_once_with(["--demo"])


@pytest.mark.asyncio
async def test_tool_events_are_bounded_and_rendered_as_literal_text():
    view = ConsoleView()
    for _ in range(50):
        await view.model.on_event(
            RuntimeEvent(
                "TOOL_RESULT",
                {"result": "[red]literal[/red]"},
                view.model.session_id,
                view.model.conversation_id,
            )
        )
    assert len(view.model.activity) == 40
    output = StringIO()
    Console(file=output, width=110, height=25).print(view.render(110, 25))
    assert "[red]literal[/red]" in output.getvalue()


def test_long_conversation_shows_latest_lines_and_can_scroll():
    view = ConsoleView()
    view.model.message("assistant", "\n".join(f"line {i}" for i in range(50)))
    output = StringIO()
    console = Console(file=output, width=70, height=25)
    console.print(view.render(70, 25))
    assert "line 49" in output.getvalue()
    assert "line 0\n" not in output.getvalue()
    assert view.history_lines > 0
    view.offset = view.history_lines
    output.seek(0)
    output.truncate()
    console.print(view.render(70, 25))
    assert "line 0" in output.getvalue()
    assert "line 49" not in output.getvalue()


def test_two_presentations_share_data_but_keep_independent_scroll_and_sanitize_at_render():
    from eurus.application.state import ConversationState

    state = ConversationState(interaction_mode="text")
    original = "\x1b[2J" + "\n".join(f"line {i}" for i in range(60))
    state.message("assistant", original)
    first, second = ConsoleView(state), ConsoleView(state)
    output = StringIO()
    console = Console(file=output, width=70, height=25)
    console.print(first.render(70, 25))
    first.offset = 5
    console.print(second.render(70, 25))
    assert first.offset == 5 and second.offset == 0
    assert state.messages[-1][1] == original
    assert "\x1b[2J" not in output.getvalue()


@pytest.mark.asyncio
async def test_real_sdk_audio_bridge_attaches_without_room_or_devices():
    from livekit.agents import AgentSession

    from eurus.adapters.audio.local import LocalAudio

    session = AgentSession()
    audio = LocalAudio(session)
    assert session.input.audio is not None
    assert session.output.audio is not None
    assert audio.toggle_mute() is True
    assert session.input.audio_enabled is False
    assert audio.toggle_mute() is False
    assert session.input.audio_enabled is True
    audio.close()
    await session.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("fail_start", [False, True])
async def test_session_releases_audio_and_closes_on_startup_failure(monkeypatch, fail_start):
    from livekit.plugins import openai

    from eurus.adapters.audio import local as console_audio
    from eurus.adapters.livekit import factory as voice_session
    from eurus.agent import agent

    stopped = asyncio.Event()

    class FakeSession:
        def __init__(self):
            self.callbacks = {}
            self.closed = False
            self.generate_reply = Mock()
            self.output = SimpleNamespace(transcription=None)
            self.input = SimpleNamespace(set_audio_enabled=Mock())

        def on(self, event):
            def register(callback):
                self.callbacks[event] = callback
                return callback

            return register

        async def start(self, **kwargs):
            if fail_start:
                raise RuntimeError("startup failed")
            self.callbacks["agent_state_changed"](SimpleNamespace(new_state="listening"))
            self.callbacks["conversation_item_added"](
                SimpleNamespace(item=SimpleNamespace(role="assistant", text_content="Hola"))
            )
            stopped.set()

        def off(self, event, callback):
            self.callbacks.pop(event, None)

        async def aclose(self):
            self.closed = True

    session = FakeSession()
    audio = Mock()
    monkeypatch.setattr(voice_session, "AgentSession", lambda **kwargs: session)
    monkeypatch.setattr(openai.realtime, "RealtimeModel", Mock())
    monkeypatch.setattr(agent, "EurusVoiceAgent", Mock())
    monkeypatch.setattr(console_audio, "LocalAudio", lambda _: audio)
    view = ConsoleView()
    controls = {}
    args = argparse.Namespace(input_device=None, output_device=None, mode="realtime")
    if fail_start:
        with pytest.raises(RuntimeError, match="startup failed"):
            await console_v2.voice_session(view, stopped, args, controls)
    else:
        await console_v2.voice_session(view, stopped, args, controls)
        assert list(view.model.messages) == [("assistant", "Hola")]
        audio.start.assert_called_once_with(None, None)
    audio.close.assert_called_once()
    assert session.closed
    assert controls == {}


@pytest.mark.asyncio
async def test_ui_unsubscribes_after_session_failure(monkeypatch):
    @contextlib.contextmanager
    def no_keyboard(_):
        yield

    async def fail(*_):
        raise RuntimeError("failed session")

    monkeypatch.setattr(console_v2, "keyboard", no_keyboard)
    monkeypatch.setattr(console_v2, "voice_session", fail)
    with pytest.raises(RuntimeError, match="failed session"):
        await console_v2.run(argparse.Namespace(demo=False))


@pytest.mark.asyncio
async def test_committed_messages_once_across_modes(monkeypatch):
    from unittest.mock import AsyncMock

    from eurus.adapters.audio import local as console_audio
    from eurus.adapters.livekit import factory as voice_session
    from eurus.agent import agent

    callbacks = {}
    stopped = asyncio.Event()
    view = ConsoleView()
    session = Mock()

    def register(event):
        def on(callback):
            callbacks[event] = callback

        return on

    session.on = register

    async def start(**_):
        callbacks["user_input_transcribed"](SimpleNamespace(is_final=True, transcript="Hola"))
        item = SimpleNamespace(role="user", text_content="Hola")
        callbacks["conversation_item_added"](SimpleNamespace(item=item))
        view.model.interaction_mode = "text"
        callbacks["user_input_transcribed"](SimpleNamespace(is_final=False, transcript="late"))
        assert view.model.partial == ""
        callbacks["conversation_item_added"](
            SimpleNamespace(item=SimpleNamespace(role="user", text_content="typed"))
        )
        callbacks["conversation_item_added"](
            SimpleNamespace(item=SimpleNamespace(role="assistant", text_content="answer"))
        )
        callbacks["function_tools_executed"](
            SimpleNamespace(
                function_calls=[SimpleNamespace(name="get_time")],
                function_call_outputs=[SimpleNamespace(output="12:00")],
            )
        )
        view.model.interaction_mode = "voice"
        stopped.set()

    session.start = start
    session.aclose = AsyncMock()
    monkeypatch.setattr(voice_session, "create_session", AsyncMock(return_value=session))
    monkeypatch.setattr(agent, "EurusVoiceAgent", Mock())
    monkeypatch.setattr(console_audio, "LocalAudio", Mock())
    await console_v2.voice_session(
        view,
        stopped,
        argparse.Namespace(input_device=None, output_device=None, mode="pipeline"),
        {},
    )
    assert list(view.model.messages) == [
        ("user", "Hola"),
        ("user", "typed"),
        ("assistant", "answer"),
    ]
    assert view.model.activity[-1].payload["result"] == "12:00"
    session.aclose.assert_awaited_once()


def test_voice_status_shows_microphone_gate_and_manual_mute():
    view = ConsoleView()
    view.model.interaction_mode = "voice"
    assert view._mic_label() == "MIC activo"
    view.model.mic_open = False
    assert "m para hablar" in view._mic_label()
    view.model.muted = True
    assert view._mic_label() == "MIC apagado"
    output = io.StringIO()
    Console(file=output, width=110, height=25).print(view.render(110, 25))
    assert "MIC apagado" in output.getvalue()


def test_bridge_marker_shows_the_bridged_project():
    view = ConsoleView()
    view.model.bridge, view.model.bridge_label = "acp-1", "pagos"
    output = StringIO()
    Console(file=output, width=110, height=25).print(view.render(110, 25))
    assert "[puente: pagos]" in output.getvalue()
    view.model.clear_conversation()
    output = StringIO()
    Console(file=output, width=110, height=25).print(view.render(110, 25))
    assert "puente" not in output.getvalue()
