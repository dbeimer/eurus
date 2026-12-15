import io
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import numpy as np
import pytest

from eurus.adapters.audio import kokoro as local_kokoro
from eurus.adapters.livekit import factory as voice_session


@pytest.fixture
def backend(monkeypatch, tmp_path):
    engine = SimpleNamespace(
        get_voices=lambda: ["ef_dora", "em_alex"],
        create=Mock(return_value=(np.full(2400, 0.25, dtype=np.float32), 24000)),
    )
    factory = SimpleNamespace(from_session=Mock(return_value=engine))
    runtime = SimpleNamespace(SessionOptions=Mock(), InferenceSession=Mock())
    monkeypatch.setitem(sys.modules, "kokoro_onnx", SimpleNamespace(Kokoro=factory))
    monkeypatch.setitem(sys.modules, "onnxruntime", runtime)
    monkeypatch.setattr(local_kokoro, "download_asset", lambda root, name: root / name)
    speech = local_kokoro.LocalKokoroTTS(download_root=str(tmp_path))
    return speech, engine, runtime


@pytest.mark.asyncio
async def test_kokoro_emits_livekit_pcm_frames_without_cloud(backend):
    speech, engine, runtime = backend
    await speech.load()
    frames = []
    async with speech.synthesize("Hola, soy Eurus.") as stream:
        async for event in stream:
            frames.append(event.frame)
    # LiveKit may append a short silent frame to mark the flushed segment.
    assert 2400 <= sum(frame.samples_per_channel for frame in frames) <= 2880
    assert all(frame.sample_rate == 24000 and frame.num_channels == 1 for frame in frames)
    pcm = b"".join(frame.data.tobytes() for frame in frames)
    samples = np.frombuffer(pcm, dtype=np.int16)
    assert samples[:2400].mean() == pytest.approx(8191, abs=1)
    assert np.all(samples[2400:] == 0)
    engine.create.assert_called_once_with("Hola, soy Eurus.", voice="ef_dora", speed=1.0, lang="es")
    runtime.InferenceSession.assert_called_once()
    assert runtime.InferenceSession.call_args.kwargs["providers"] == ["CPUExecutionProvider"]
    assert runtime.SessionOptions.return_value.intra_op_num_threads == 2
    await speech.aclose()


@pytest.mark.asyncio
async def test_kokoro_rejects_unavailable_voice_before_microphone_start(backend):
    speech, _, _ = backend
    speech._voice = "missing"
    with pytest.raises(ValueError, match="Voz Kokoro no disponible"):
        await speech.load()


@pytest.mark.asyncio
async def test_pipeline_selects_local_kokoro_without_constructing_cloud_tts(monkeypatch):
    speech = SimpleNamespace(load=AsyncMock())
    factory = Mock(return_value=speech)
    monkeypatch.setattr(local_kokoro, "LocalKokoroTTS", factory)
    monkeypatch.setattr(
        "eurus.adapters.audio.mlx_whisper.MlxWhisperSTT",
        Mock(return_value=SimpleNamespace(load=AsyncMock())),
    )
    session, cloud_tts = Mock(), Mock()
    monkeypatch.setattr(voice_session, "AgentSession", session)
    monkeypatch.setattr(voice_session.inference, "VAD", Mock())
    monkeypatch.setattr(voice_session.openai, "LLM", Mock())
    monkeypatch.setattr(voice_session.openai, "TTS", cloud_tts)
    await voice_session.create_session(
        {
            "pipeline": {
                "tts_provider": "kokoro",
                "kokoro": {"voice": "ef_dora"},
            }
        },
        "pipeline",
    )
    factory.assert_called_once_with(voice="ef_dora")
    speech.load.assert_awaited_once()
    assert session.call_args.kwargs["tts"] is speech
    cloud_tts.assert_not_called()


def test_download_reuses_complete_file_and_cleans_failed_attempt(monkeypatch, tmp_path):
    existing = tmp_path / "voices.bin"
    existing.write_bytes(b"already downloaded")
    fetch = Mock()
    monkeypatch.setattr(local_kokoro.urllib.request, "urlopen", fetch)
    assert local_kokoro.download_asset(tmp_path, "voices.bin") == existing
    fetch.assert_not_called()
    fetch.side_effect = OSError("offline")
    with pytest.raises(OSError, match="offline"):
        local_kokoro.download_asset(tmp_path, "model.onnx")
    assert not (tmp_path / "model.onnx").exists()
    assert not list(tmp_path.glob("*.part"))
    fetch.side_effect = None
    fetch.return_value = io.BytesIO(b"complete model")
    assert local_kokoro.download_asset(tmp_path, "model.onnx").read_bytes() == b"complete model"
