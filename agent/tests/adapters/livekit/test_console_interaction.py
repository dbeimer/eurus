import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from eurus.adapters.livekit.backend import LiveKitBackend
from eurus.application.conversation import InteractionController
from eurus.application.state import ConversationState


@pytest.mark.asyncio
async def test_toggle_serializes_and_preserves_session_and_history():
    state = ConversationState()
    state.message("user", "earlier")
    draft = "unsent"
    settled = asyncio.Event()

    async def wait_for_settle(**_):
        await settled.wait()

    session = Mock(interrupt=AsyncMock(side_effect=wait_for_settle))
    audio = Mock()
    controller = InteractionController(state, LiveKitBackend(session), audio)
    assert controller.launch("toggle")
    assert not controller.launch("toggle")
    await asyncio.sleep(0)
    audio.suspend.assert_called_once()
    assert state.interaction_mode == "text"
    assert state.transitioning
    settled.set()
    await controller.task
    assert not state.transitioning
    assert controller.session.session is session
    assert list(state.messages) == [("user", "earlier")]
    assert draft == "unsent"
    session.generate_reply.assert_not_called()
    assert controller.launch("toggle")
    await controller.task
    audio.resume.assert_called_once()
    assert state.interaction_mode == "voice"
    await controller.aclose()


@pytest.mark.asyncio
async def test_failed_restore_keeps_text_and_cleanup_cancels_transition():
    state = ConversationState()
    session = Mock(interrupt=AsyncMock())
    audio = Mock()
    controller = InteractionController(state, LiveKitBackend(session), audio)
    controller.launch("toggle")
    await controller.task
    audio.resume.side_effect = RuntimeError("no device")
    controller.launch("toggle")
    await controller.task
    assert state.interaction_mode == "text"
    assert "no device" in state.result.detail

    async def never_settle(**_):
        await asyncio.Event().wait()

    session.interrupt.side_effect = never_settle
    controller.launch("toggle")
    await asyncio.sleep(0)
    await controller.aclose()
    assert controller.task.cancelled()
    assert not state.transitioning


class Reply:
    def __init__(self, error=None):
        self.error = error
        self.finished = asyncio.Event()

    def __await__(self):
        return self.finished.wait().__await__()

    def exception(self):
        return self.error


@pytest.mark.asyncio
@pytest.mark.parametrize("engine", ["pipeline", "realtime"])
async def test_submit_retains_draft_when_busy_and_reports_handle_failure(engine):
    state = ConversationState()
    state.state = "listening"
    state.interaction_mode = "text"
    reply = Reply(RuntimeError("generation failed"))
    session = Mock(generate_reply=Mock(return_value=reply))
    session.engine = engine
    controller = InteractionController(state, LiveKitBackend(session), Mock())
    draft = "   "
    assert not controller.submit(draft)
    draft = "Hola"
    assert controller.submit(draft)
    assert not hasattr(state, "draft")
    assert state.busy
    session.generate_reply.assert_called_once()
    assert session.generate_reply.call_args.kwargs["user_input"] == "Hola"
    assert "text conversation" in session.generate_reply.call_args.kwargs["instructions"]
    draft = "next"
    assert not controller.submit(draft)
    assert draft == "next"
    reply.finished.set()
    await controller.reply_task
    assert "generation failed" in state.result.detail
    assert not state.busy
    session.generate_reply.side_effect = RuntimeError("not accepted")
    assert not controller.submit(draft)
    assert draft == "next"
    await controller.aclose()


@pytest.mark.asyncio
async def test_audio_policy_failure_prevents_billable_generation(monkeypatch):
    state = ConversationState()
    state.state = "listening"
    state.interaction_mode = "text"
    draft = "no audio please"
    session = Mock()
    controller = InteractionController(state, LiveKitBackend(session), Mock())
    monkeypatch.setattr(
        "eurus.adapters.livekit.backend.set_response_audio",
        Mock(
            side_effect=RuntimeError("modality update failed"),
        ),
    )
    assert not controller.submit(draft)
    session.generate_reply.assert_not_called()
    assert draft == "no audio please"
    assert "modality update failed" in state.result.detail
    await controller.aclose()
