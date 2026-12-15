import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from eurus.application import transcript
from eurus.application.conversation import InteractionController
from eurus.application.state import ConversationState


@pytest.fixture
def path(tmp_path, monkeypatch):
    monkeypatch.setattr(transcript, "PATH", tmp_path / "conversation.json")
    monkeypatch.setattr(transcript, "LIMIT", 2)
    return transcript.PATH


def test_save_load_clear_round_trip(path):
    transcript.save([("user", "hola"), ("assistant", "qué tal"), ("tool", "ignored")])
    assert transcript.load() == [("user", "hola"), ("assistant", "qué tal")]
    assert not path.with_suffix(".tmp").exists()
    transcript.clear()
    assert transcript.load() == [] and json.loads(path.read_text()) == []
    path.write_text("not json")
    assert transcript.load() == []


def test_save_failure_is_logged_not_raised(tmp_path, monkeypatch):
    monkeypatch.setattr(transcript, "PATH", tmp_path / "file" / "x.json")
    (tmp_path / "file").write_text("")  # parent is a file: mkdir and write fail
    transcript.save([("user", "a")])


@pytest.mark.parametrize(
    "metadata, expected",
    [
        ("", False),
        (None, False),
        ("{bad", False),
        ('{"resume": "yes"}', False),
        ('{"resume": true, "mcpServers": []}', True),
    ],
)
def test_wants_resume(metadata, expected):
    assert transcript.wants_resume(metadata) is expected


@pytest.mark.asyncio
async def test_restore_fills_model_history_and_state_within_limit(path):
    from livekit.agents import llm

    agent = SimpleNamespace(chat_ctx=llm.ChatContext(), update_chat_ctx=AsyncMock())
    runtime = SimpleNamespace(
        agent=agent, state=ConversationState(), bus=Mock(emit=AsyncMock()), session=Mock()
    )
    runtime.session._activity = None
    saved = [("user", "uno"), ("assistant", "dos"), ("user", "tres")]
    assert await transcript.restore(runtime, saved) == 2  # LIMIT = 2 keeps the last two
    ctx = agent.update_chat_ctx.call_args.args[0]
    assert [(i.role, i.text_content) for i in ctx.items] == [("assistant", "dos"), ("user", "tres")]
    assert list(runtime.state.messages) == [("assistant", "dos"), ("user", "tres")]
    assert runtime.bus.emit.call_args.args[0] == "SESSION_RETRIEVED"


class Backend:
    input = output = True

    def set_input_audio(self, enabled):
        pass

    def set_output_audio(self, enabled):
        pass

    def audio_policy(self, enabled):
        pass

    def clear_user_turn(self):
        pass

    async def interrupt(self, *, force):
        pass

    async def reset(self):
        pass

    async def prepare_voice(self):
        pass

    def generate_reply(self, **kwargs):
        return asyncio.create_task(asyncio.sleep(0))


@pytest.mark.asyncio
async def test_reset_empties_the_saved_transcript(path):
    transcript.save([("user", "hola")])
    controller = InteractionController(ConversationState(interaction_mode="text"), Backend())
    assert controller.launch("reset")
    assert (await controller.task).code == "reset_complete"
    assert transcript.load() == []
