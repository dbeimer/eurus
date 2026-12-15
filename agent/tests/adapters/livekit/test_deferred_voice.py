import asyncio
from contextlib import aclosing
from unittest.mock import AsyncMock, Mock

import pytest
from livekit.agents import Agent
from livekit.agents.utils import http_context

from eurus.adapters.audio.local import DeferredLocalAudio
from eurus.adapters.livekit import factory
from eurus.adapters.livekit.session import SessionRuntime
from eurus.application.state import ConversationState


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["openai", "phonon"])
async def test_text_starts_without_voice_and_prepares_once_without_replacing_session(
    monkeypatch, provider
):
    monkeypatch.setenv("EURUS_OPENAI_API_KEY", "unused")
    components = tuple(Mock(aclose=AsyncMock()) for _ in range(3))
    loader = AsyncMock(return_value=components)
    monkeypatch.setattr(factory, "_load_voice", loader)

    class TextAgent(Agent):
        async def llm_node(self, chat_ctx, tools, model_settings):
            yield "answer"

    async with http_context.open():
        session = await factory.create_session(
            {"pipeline": {"tts_provider": provider}}, "pipeline", interaction="text"
        )
        state = ConversationState(interaction_mode="text")
        runtime = SessionRuntime(session, state)
        try:
            await runtime.start(TextAgent(instructions="identity"))
            loader.assert_not_called()
            assert runtime.interaction.submit("earlier")
            await runtime.interaction.reply_task
            assert ("user", "earlier") in state.messages
            resources = session._eurus_voice
            assert runtime.interaction.set_mode("voice")
            assert (await runtime.interaction.task).accepted
            assert runtime.session is session
            assert state.interaction_mode == "voice"
            assert ("user", "earlier") in state.messages
            assert runtime.interaction.set_mode("text")
            await runtime.interaction.task
            assert runtime.interaction.set_mode("voice")
            await runtime.interaction.task
            loader.assert_awaited_once()
            assert resources.ready.is_set()
        finally:
            await runtime.aclose()
        for component in components:
            component.aclose.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["openai", "phonon"])
async def test_voice_preparation_failure_leaves_text_usable_and_can_retry(monkeypatch, provider):
    monkeypatch.setenv("EURUS_OPENAI_API_KEY", "unused")
    loader = AsyncMock(side_effect=RuntimeError("missing voice credential"))
    monkeypatch.setattr(factory, "_load_voice", loader)
    session = await factory.create_session(
        {"pipeline": {"tts_provider": provider}}, "pipeline", interaction="text"
    )
    session.interrupt = AsyncMock()
    session.clear_user_turn = Mock()
    state = ConversationState(interaction_mode="text")
    runtime = SessionRuntime(session, state)
    state.message("user", "retained")
    try:
        runtime.interaction.set_mode("voice")
        result = await runtime.interaction.task
        assert result.code == "mode_failed"
        assert state.interaction_mode == "text"
        assert not session.input.audio_enabled and not session.output.audio_enabled
        assert list(state.messages) == [("user", "retained")]
        assert runtime.interaction.set_mode("voice")
        await runtime.interaction.task
        assert loader.await_count == 2
    finally:
        await runtime.aclose()


def test_local_audio_not_acquired_until_voice_and_mute_preserved():
    bridge = Mock()
    factory = Mock(return_value=bridge)
    audio = DeferredLocalAudio(Mock(), factory)
    audio.start("mic", "speaker")
    assert audio.toggle_mute()
    factory.assert_not_called()
    audio.suspend()
    audio.resume()
    factory.assert_called_once()
    bridge.start.assert_called_once_with("mic", "speaker")
    bridge.toggle_mute.assert_called_once()
    audio.suspend()
    audio.resume()
    factory.assert_called_once()
    audio.close()
    audio.close()
    bridge.close.assert_called_once()


@pytest.mark.asyncio
async def test_partial_voice_load_releases_acquired_components(monkeypatch):
    from eurus.adapters.audio import mlx_whisper

    monkeypatch.setenv("EURUS_OPENAI_API_KEY", "unused")
    speech = Mock(aclose=AsyncMock())
    recognition = Mock(
        load=AsyncMock(side_effect=RuntimeError("model unavailable")), aclose=AsyncMock()
    )
    monkeypatch.setattr(factory.openai, "TTS", Mock(return_value=speech))
    monkeypatch.setattr(mlx_whisper, "MlxWhisperSTT", Mock(return_value=recognition))
    with pytest.raises(RuntimeError, match="model unavailable"):
        await factory._load_voice({})
    recognition.aclose.assert_awaited_once()
    speech.aclose.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["pocket_tts", "phonon"])
async def test_local_streaming_survives_real_session_mode_changes(monkeypatch, provider):
    from eurus.adapters.audio.phonon import PhononTTS
    from eurus.adapters.audio.pocket_tts import PocketTTS

    monkeypatch.setenv("EURUS_OPENAI_API_KEY", "unused")
    speech = PhononTTS() if provider == "phonon" else PocketTTS()
    completion = asyncio.Event()

    async def generate(text, timeout):
        yield b"\x01\x00" * 1920
        await completion.wait()

    monkeypatch.setattr(speech, "_audio", generate)
    components = (Mock(aclose=AsyncMock()), speech, Mock(aclose=AsyncMock()))
    loader = AsyncMock(return_value=components)
    monkeypatch.setattr(factory, "_load_voice", loader)
    monkeypatch.setattr(
        "eurus.adapters.audio.pocket_tts.asyncio.create_subprocess_exec",
        AsyncMock(side_effect=AssertionError("native models must stay unloaded")),
    )
    async with http_context.open():
        session = await factory.create_session(
            {"pipeline": {"tts_provider": provider}}, "pipeline", interaction="text"
        )
        runtime = SessionRuntime(session, ConversationState(interaction_mode="text"))
        agent = Agent(instructions="test")
        try:
            assert session._eurus_voice.tts.capabilities.streaming
            await runtime.start(agent)
            loader.assert_not_called()
            for mode in ("voice", "text", "voice"):
                assert runtime.interaction.set_mode(mode)
                assert (await runtime.interaction.task).accepted
                assert runtime.session is session
            loader.assert_awaited_once()

            async def tokens():
                # The SDK sentence tokenizer merges sentences under 20 chars with the next one.
                yield "Hola mundo, esta frase es completa. "
                await completion.wait()

            async with aclosing(agent.tts_node(tokens(), {})) as audio:
                frame = await asyncio.wait_for(anext(audio), 1)
                assert frame.sample_rate == 24000
                assert not completion.is_set()
        finally:
            completion.set()
            await runtime.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "provider, target",
    [
        ("pocket_tts", "eurus.adapters.audio.pocket_tts.PocketTTS"),
        ("phonon", "eurus.adapters.audio.phonon.PhononTTS"),
    ],
)
async def test_local_partial_failure_closes_tts_before_retry(monkeypatch, provider, target):
    speech = Mock(load=AsyncMock(), aclose=AsyncMock())
    constructor = Mock(return_value=speech)
    monkeypatch.setattr(target, constructor)
    recognition = Mock(load=AsyncMock(side_effect=RuntimeError("missing STT")), aclose=AsyncMock())
    monkeypatch.setattr(
        "eurus.adapters.audio.mlx_whisper.MlxWhisperSTT", Mock(return_value=recognition)
    )
    cloud = Mock(side_effect=AssertionError("cloud TTS"))
    monkeypatch.setattr(factory.openai, "TTS", cloud)
    with pytest.raises(RuntimeError, match="missing STT"):
        await factory._load_voice({"pipeline": {"tts_provider": provider}})
    speech.load.assert_awaited_once()
    speech.aclose.assert_awaited_once()
    recognition.aclose.assert_awaited_once()
    cloud.assert_not_called()


@pytest.mark.asyncio
async def test_missing_pocket_binary_leaves_text_usable_and_can_retry(monkeypatch):
    monkeypatch.setenv("EURUS_OPENAI_API_KEY", "unused")
    session = await factory.create_session(
        {
            "pipeline": {
                "tts_provider": "pocket_tts",
                "pocket_tts": {"binary_path": "missing-rust-binary"},
            }
        },
        "pipeline",
        interaction="text",
    )
    session.interrupt = AsyncMock()
    session.clear_user_turn = Mock()
    runtime = SessionRuntime(session, ConversationState(interaction_mode="text"))
    try:
        for _ in range(2):
            assert runtime.interaction.set_mode("voice")
            assert (await runtime.interaction.task).code == "mode_failed"
            assert runtime.state.interaction_mode == "text"
            assert not session._eurus_voice.ready.is_set()
    finally:
        await runtime.aclose()
