import sys
from unittest.mock import AsyncMock, Mock

import pytest

from eurus.adapters.audio.phonon import PhononTTS
from eurus.adapters.livekit import factory


@pytest.mark.asyncio
async def test_selects_phonon_and_prepares_before_stt_without_cloud(monkeypatch):
    speech = Mock(load=AsyncMock(), aclose=AsyncMock())
    constructor = Mock(return_value=speech)
    monkeypatch.setattr("eurus.adapters.audio.phonon.PhononTTS", constructor)
    recognition = Mock(load=AsyncMock(), aclose=AsyncMock())
    monkeypatch.setattr(
        "eurus.adapters.audio.mlx_whisper.MlxWhisperSTT", Mock(return_value=recognition)
    )
    cloud = Mock(side_effect=AssertionError("cloud TTS"))
    monkeypatch.setattr(factory.openai, "TTS", cloud)
    monkeypatch.setattr(factory.inference, "VAD", Mock())
    calls = Mock()
    calls.attach_mock(speech.load, "tts")
    calls.attach_mock(recognition.load, "stt")
    components = await factory._load_voice(
        {"pipeline": {"tts_provider": "phonon", "phonon": {"language": "pt"}}}
    )
    assert components[1] is speech
    constructor.assert_called_once_with(language="pt")
    assert [call[0] for call in calls.mock_calls] == ["tts", "stt"]
    cloud.assert_not_called()
    await factory.close_components(components)


@pytest.mark.asyncio
async def test_real_text_session_does_not_load_native_runtime_and_failed_voice_can_retry(
    monkeypatch,
):
    monkeypatch.setenv("EURUS_OPENAI_API_KEY", "unused")
    monkeypatch.setitem(sys.modules, "ptts", None)
    session = await factory.create_session(
        {"pipeline": {"tts_provider": "phonon"}}, "pipeline", interaction="text"
    )
    resources = session._eurus_voice
    try:
        assert resources.tts.capabilities.streaming
        assert resources.components is None
        for _ in range(2):
            with pytest.raises(RuntimeError, match="grupo voice"):
                await resources.prepare()
            assert not resources.ready.is_set() and resources.components is None
    finally:
        await resources.aclose()
        await factory.close_components(session._eurus_components)


@pytest.mark.asyncio
async def test_sessions_do_not_share_native_engines(monkeypatch):
    from types import SimpleNamespace

    engines = [
        SimpleNamespace(
            sample_rate=24000, languages=["en", "fr", "de", "es", "pt"], voices=["default"]
        )
        for _ in range(2)
    ]
    constructor = Mock(side_effect=engines)
    monkeypatch.setitem(sys.modules, "ptts", SimpleNamespace(TTS=constructor))
    first, second = PhononTTS(), PhononTTS()
    try:
        await first.load()
        await second.load()
        assert first._engine is engines[0] and second._engine is engines[1]
        await first.aclose()
        assert second._engine is engines[1]
    finally:
        await first.aclose()
        await second.aclose()
