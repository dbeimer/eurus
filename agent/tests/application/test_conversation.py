import asyncio

import pytest

from eurus.application.conversation import InteractionController
from eurus.application.state import ConversationState


class Backend:
    def __init__(self):
        self.input = self.output = True
        self.reset_error = False
        self.sent = []

    def set_input_audio(self, enabled):
        self.input = enabled

    def set_output_audio(self, enabled):
        self.output = enabled

    def audio_policy(self, enabled):
        self.output = enabled

    def clear_user_turn(self):
        pass

    async def interrupt(self, *, force):
        pass

    async def reset(self):
        if self.reset_error:
            raise RuntimeError("reset rejected")

    async def prepare_voice(self):
        pass

    def generate_reply(self, **kwargs):
        self.sent.append(kwargs["user_input"])
        return asyncio.create_task(asyncio.sleep(0))


@pytest.mark.asyncio
async def test_core_operations_use_only_ports_and_report_structured_results():
    state = ConversationState(interaction_mode="text", state="listening")
    backend = Backend()
    controller = InteractionController(state, backend)
    result = controller.submit("hola")
    assert result.accepted and result.code == "reply_started"
    assert controller.submit("next").code == "busy"
    assert (await controller.reply_task).code == "reply_complete"
    assert backend.sent == ["hola"] and not backend.output
    backend.reset_error = True
    assert controller.launch("reset")
    assert (await controller.task).code == "reset_failed"
    assert state.phase == "blocked"
    assert controller.submit("blocked").code == "blocked"
    backend.reset_error = False
    assert controller.launch("reset")
    assert (await controller.task).code == "reset_complete"
    assert state.conversation_id == 1 and state.phase == "ready"
    assert controller.set_mode("voice")
    assert (await controller.task).code == "mode_complete"
    assert state.interaction_mode == "voice"
    assert controller.set_mode("voice").code == "unchanged"
    await controller.aclose()
    await controller.aclose()
    assert state.phase == "closed"


def test_mute_key_reopens_gated_microphone_while_assistant_speaks():
    state = ConversationState(interaction_mode="voice", state="speaking")
    backend = Backend()
    backend.input = False  # gated by the runtime when speaking started
    state.mic_open = False
    controller = InteractionController(state, backend, None)
    assert controller.toggle_mute() is False
    assert backend.input is True and state.muted is False and state.mic_open is True
    state.state = "listening"
    assert controller.toggle_mute() is True
    assert backend.input is False and state.muted is True
    state.state = "speaking"
    assert controller.toggle_mute() is False  # muted by hand: a press unmutes normally
    assert backend.input is True


@pytest.mark.asyncio
async def test_before_reset_hooks_run_in_order_and_a_failure_does_not_block_reset():
    state = ConversationState(interaction_mode="text", state="listening")
    controller = InteractionController(state, Backend())
    calls = []

    async def first():
        calls.append(("first", state.conversation_id))

    async def broken():
        calls.append(("broken", state.conversation_id))
        raise RuntimeError("hook failed")

    async def last():
        calls.append(("last", state.conversation_id))

    controller.before_reset[:] = [first, broken, last]
    assert controller.launch("reset")
    assert (await controller.task).code == "reset_complete"
    assert calls == [("first", 0), ("broken", 0), ("last", 0)]  # before the conversation clears
    assert state.conversation_id == 1
