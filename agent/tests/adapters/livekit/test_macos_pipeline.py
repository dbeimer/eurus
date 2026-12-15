import subprocess
import sys
from unittest.mock import AsyncMock, Mock

import pytest

from eurus.adapters.livekit import factory
from eurus.tools.reading_tool import LOCAL_TTS


@pytest.mark.asyncio
async def test_factory_selects_macos_providers_and_loads_them_before_the_microphone(monkeypatch):
    speech = Mock(load=AsyncMock(), aclose=AsyncMock())
    recognition = Mock(load=AsyncMock(), aclose=AsyncMock())
    monkeypatch.setattr("eurus.adapters.audio.macos_tts.MacosTTS", Mock(return_value=speech))
    monkeypatch.setattr("eurus.adapters.audio.macos_stt.MacosSTT", Mock(return_value=recognition))
    other = Mock(side_effect=AssertionError("unselected provider"))
    monkeypatch.setattr("eurus.adapters.audio.mlx_whisper.MlxWhisperSTT", other)
    monkeypatch.setattr("eurus.adapters.audio.phonon.PhononTTS", other)
    monkeypatch.setattr(factory.inference, "VAD", Mock(return_value=Mock(aclose=AsyncMock())))
    config = {
        "pipeline": {
            "stt_provider": "macos_stt",
            "tts_provider": "macos_tts",
            "macos_tts": {"rate": 0.4},
            "macos_stt": {"locale": "es"},
        }
    }
    components = await factory._load_voice(config)
    assert components[:2] == (recognition, speech)
    speech.load.assert_awaited_once()
    recognition.load.assert_awaited_once()
    await factory.close_components(components)


@pytest.mark.asyncio
async def test_text_mode_does_not_start_the_helper_but_knows_both_are_streaming(monkeypatch):
    monkeypatch.setenv("EURUS_OPENAI_API_KEY", "unused")
    started = Mock(side_effect=AssertionError("helper started in text mode"))
    monkeypatch.setattr("eurus.adapters.audio.macos_stt.asyncio.create_subprocess_exec", started)
    session = await factory.create_session(
        {"pipeline": {"stt_provider": "macos_stt", "tts_provider": "macos_tts"}},
        "pipeline",
        interaction="text",
    )
    resources = session._eurus_voice
    assert resources.stt_streaming and resources.tts_streaming and resources.components is None
    started.assert_not_called()
    await resources.aclose()


@pytest.mark.asyncio
async def test_unknown_stt_provider_message_lists_macos_stt(monkeypatch):
    monkeypatch.setenv("EURUS_OPENAI_API_KEY", "unused")
    with pytest.raises(ValueError, match="macos_stt"):
        await factory._load_voice({"pipeline": {"tts_provider": "openai", "stt_provider": "x"}})


def test_importing_the_adapters_loads_no_native_or_other_engines():
    code = (
        "import sys; sys.modules.update(AVFoundation=None, Foundation=None);"
        "import eurus.adapters.audio.macos_stt, eurus.adapters.audio.macos_tts;"
        "bad = [m for m in ('mlx_whisper', 'faster_whisper', 'torch', 'ptts') if m in sys.modules];"
        "assert not bad, bad"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_reading_tool_offers_macos_tts():
    assert "macos_tts" in LOCAL_TTS
