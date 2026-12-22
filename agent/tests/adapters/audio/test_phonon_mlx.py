import sys
from types import SimpleNamespace

import numpy as np
import pytest

from eurus.adapters.audio import phonon
from eurus.config.settings import ConfigurationError, phonon_options


class FakeModel:
    sample_rate = 24000

    def __init__(self):
        self.calls = []
        self.closed = False

    def generate(self, text, *, voice, stream, streaming_interval):
        self.calls.append((text, voice, stream, streaming_interval))
        try:
            yield SimpleNamespace(audio=np.full(1920, 0.25, dtype=np.float32))
            yield SimpleNamespace(audio=np.zeros(0, dtype=np.float32))  # empty final chunk
            yield SimpleNamespace(audio=np.full(1920, 0.25, dtype=np.float32))
        finally:
            self.closed = True


@pytest.fixture
def mlx(monkeypatch):
    model = FakeModel()
    loads = []

    def load(source):
        loads.append(source)
        return model

    utils = SimpleNamespace(load=load)
    monkeypatch.setitem(sys.modules, "mlx_audio", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "mlx_audio.tts", SimpleNamespace(utils=utils))
    monkeypatch.setitem(sys.modules, "mlx_audio.tts.utils", utils)
    monkeypatch.setitem(sys.modules, "ptts", None)  # the mlx runtime must not need ptts
    return model, loads


@pytest.mark.asyncio
async def test_mlx_runtime_streams_the_spanish_checkpoint(mlx):
    model, loads = mlx
    speech = phonon.PhononTTS(model="spanish", runtime="mlx")
    try:
        await speech.load()
        assert loads == ["gradium/phonon-40m-es"]
        assert speech.provider == "phonon-mlx-local"
        async with speech.synthesize("Hola mundo") as stream:
            frames = [event.frame async for event in stream]
        pcm = np.frombuffer(b"".join(f.data.tobytes() for f in frames), dtype="<i2")
        assert np.count_nonzero(pcm == 8191) == 3840
        assert model.calls == [("Hola mundo", None, True, 0.08)]
        assert model.closed
    finally:
        await speech.aclose()


@pytest.mark.asyncio
async def test_mlx_runtime_uses_voice_files_and_a_local_checkpoint(mlx, tmp_path):
    model, loads = mlx
    speech = phonon.PhononTTS(
        model="spanish",
        runtime="mlx",
        streaming_interval=0.16,
        voice="halsey",
        voice_path=str(tmp_path / "halsey.safetensors"),
        model_path=str(tmp_path / "phonon"),
    )
    try:
        await speech.load()
        assert loads == [str(tmp_path / "phonon")]
        [_ async for _ in speech._audio("Hola")]
        assert model.calls == [("Hola", str(tmp_path / "halsey.safetensors"), True, 0.16)]
    finally:
        await speech.aclose()


@pytest.mark.asyncio
async def test_cancel_closes_the_mlx_generator(mlx):
    model, _ = mlx
    speech = phonon.PhononTTS(model="spanish", runtime="mlx")
    await speech.load()
    try:
        audio = speech._audio("Hola")
        await anext(audio)
        await audio.aclose()
        assert model.closed
    finally:
        await speech.aclose()


@pytest.mark.asyncio
async def test_missing_mlx_audio_says_how_to_install(monkeypatch):
    monkeypatch.setitem(sys.modules, "mlx_audio", None)
    monkeypatch.setitem(sys.modules, "mlx_audio.tts.utils", None)
    speech = phonon.PhononTTS(model="spanish", runtime="mlx")
    with pytest.raises(RuntimeError, match="--group mlx-tts"):
        await speech.load()
    await speech.aclose()


@pytest.mark.parametrize(
    "options",
    [
        {"runtime": "gpu"},
        {"runtime": "mlx"},  # multilingual: mlx-audio can't pick the language
        {"runtime": "mlx", "model": "spanish", "streaming_interval": 0.01},
        {"runtime": "mlx", "model": "spanish", "streaming_interval": "0.1"},
        {"streaming_interval": 0.08},  # only for mlx
    ],
)
def test_runtime_options_are_validated(options):
    with pytest.raises(ConfigurationError):
        phonon_options(options)


def test_ptts_stays_the_default_runtime():
    assert "runtime" not in phonon_options({"model": "spanish"})
    assert phonon_options({"model": "spanish", "runtime": "mlx"})["streaming_interval"] == 0.08
