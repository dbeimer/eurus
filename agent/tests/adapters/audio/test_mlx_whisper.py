import asyncio
import subprocess
import sys
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
from livekit import rtc

from eurus.adapters.audio.mlx_whisper import MlxWhisperSTT


@pytest.fixture
def runtime(monkeypatch, tmp_path):
    calls = []
    gate = threading.Event()
    gate.set()

    def transcribe(audio, **kwargs):
        gate.wait(2)
        calls.append((np.asarray(audio), kwargs))
        return {"text": " Hola mundo ", "language": "es"}

    download = Mock(return_value=str(tmp_path / "snapshot"))
    monkeypatch.setitem(sys.modules, "mlx_whisper", SimpleNamespace(transcribe=transcribe))
    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=download))
    monkeypatch.setattr("eurus.adapters.audio.mlx_whisper.MEMORY_DIR", tmp_path)
    return SimpleNamespace(calls=calls, gate=gate, download=download, tmp_path=tmp_path)


def stereo_frame():
    samples = np.full((4800, 2), 8192, dtype=np.int16)
    return rtc.AudioFrame(
        data=samples.tobytes(), sample_rate=48000, num_channels=2, samples_per_channel=4800
    )


@pytest.mark.asyncio
async def test_aclose_unloads_the_model_and_empties_mlx_whisper_holder(runtime, monkeypatch):
    holder = SimpleNamespace(model=object(), model_path="p")
    monkeypatch.setitem(sys.modules, "mlx_whisper.transcribe", SimpleNamespace(ModelHolder=holder))
    cleared = []
    core = SimpleNamespace(clear_cache=lambda: cleared.append(1))
    monkeypatch.setitem(sys.modules, "mlx.core", core)
    # `import mlx.core as mx` binds the parent's attribute: the real `mlx` if another test
    # already imported it.
    monkeypatch.setitem(sys.modules, "mlx", SimpleNamespace(core=core))
    whisper = MlxWhisperSTT(download_root=str(runtime.tmp_path))
    await whisper.load()
    await whisper.aclose()
    assert holder.model is None and holder.model_path is None and cleared == [1]
    with pytest.raises(RuntimeError):  # no model: not silently reloaded
        await whisper.recognize(stereo_frame())
    assert runtime.download.call_count == 1


@pytest.mark.asyncio
async def test_stereo_48k_is_resampled_and_transcribed_with_greedy_options(runtime):
    whisper = MlxWhisperSTT(download_root=str(runtime.tmp_path))
    await whisper.load()
    runtime.download.assert_called_once_with(
        "mlx-community/whisper-small-mlx", cache_dir=str(runtime.tmp_path)
    )
    assert len(runtime.calls) == 1  # warm-up with silence
    result = await whisper.recognize(stereo_frame())
    audio, kwargs = runtime.calls[-1]
    assert result.alternatives[0].text == "Hola mundo"
    assert result.alternatives[0].language == "es"
    assert 1500 <= len(audio) <= 1700 and audio.dtype == np.float32
    assert kwargs["language"] == "es" and kwargs["temperature"] == 0.0
    assert kwargs["condition_on_previous_text"] is False and kwargs["fp16"] is True
    assert kwargs["path_or_hf_repo"] == str(runtime.tmp_path / "snapshot")
    assert kwargs["initial_prompt"] is None
    await whisper.aclose()


@pytest.mark.asyncio
async def test_prompt_and_vocabulary_are_passed_as_initial_prompt(runtime):
    whisper = MlxWhisperSTT(download_root=str(runtime.tmp_path), prompt="Habla con Eurus.")
    await whisper.load()
    await whisper.recognize(stereo_frame())
    assert runtime.calls[-1][1]["initial_prompt"] == "Habla con Eurus."
    # Edited between utterances, without reloading the model.
    (runtime.tmp_path / "VOCABULARY.md").write_text("# VOCABULARY\n- Acme\n- TaskHub\n")
    await whisper.recognize(stereo_frame())
    assert runtime.calls[-1][1]["initial_prompt"] == (
        "Habla con Eurus. Nombres que usamos: Acme, TaskHub."
    )
    await whisper.aclose()


@pytest.mark.asyncio
async def test_turbo_uses_repo_without_mlx_suffix(runtime):
    whisper = MlxWhisperSTT(model="large-v3-turbo", download_root=str(runtime.tmp_path))
    await whisper.load()
    runtime.download.assert_called_once_with(
        "mlx-community/whisper-large-v3-turbo", cache_dir=str(runtime.tmp_path)
    )
    await whisper.aclose()


@pytest.mark.asyncio
async def test_turbo_8bit_links_model_safetensors_for_mlx_whisper(runtime):
    snapshot = runtime.tmp_path / "snapshot"
    snapshot.mkdir()
    (snapshot / "model.safetensors").write_bytes(b"w")
    whisper = MlxWhisperSTT(model="large-v3-turbo-8bit", download_root=str(runtime.tmp_path))
    await whisper.load()
    runtime.download.assert_called_once_with(
        "mlx-community/whisper-large-v3-turbo-8bit", cache_dir=str(runtime.tmp_path)
    )
    assert (snapshot / "weights.safetensors").read_bytes() == b"w"
    await whisper.aclose()


@pytest.mark.asyncio
async def test_concurrent_requests_are_serialized(runtime):
    whisper = MlxWhisperSTT(download_root=str(runtime.tmp_path), language="auto")
    await whisper.load()
    runtime.gate.clear()
    first = asyncio.create_task(whisper.recognize(stereo_frame()))
    second = asyncio.create_task(whisper.recognize(stereo_frame()))
    await asyncio.sleep(0.1)
    assert len(runtime.calls) == 1 and not first.done() and not second.done()
    runtime.gate.set()
    results = await asyncio.gather(first, second)
    assert [r.alternatives[0].text for r in results] == ["Hola mundo", "Hola mundo"]
    assert runtime.calls[-1][1]["language"] is None
    await whisper.aclose()


@pytest.mark.asyncio
async def test_missing_runtime_names_requirements_and_keeps_object_usable(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "mlx_whisper", None)
    whisper = MlxWhisperSTT(download_root=str(tmp_path))
    with pytest.raises(RuntimeError, match="grupo voice"):
        await whisper.load()
    with pytest.raises(RuntimeError, match="preparar voz"):
        await whisper.recognize(stereo_frame())


@pytest.mark.asyncio
async def test_download_failure_is_redacted(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "mlx_whisper", SimpleNamespace(transcribe=Mock()))
    monkeypatch.setitem(
        sys.modules,
        "huggingface_hub",
        SimpleNamespace(snapshot_download=Mock(side_effect=OSError("hf_SECRET /Users/x"))),
    )
    whisper = MlxWhisperSTT(download_root=str(tmp_path))
    with pytest.raises(RuntimeError) as error:
        await whisper.load()
    assert "SECRET" not in str(error.value) and "/Users" not in str(error.value)
    assert error.value.__cause__ is None


def test_import_has_no_side_effects_without_runtime():
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; sys.modules.update(mlx=None, mlx_whisper=None, torch=None); "
            "from eurus.adapters.audio.mlx_whisper import MlxWhisperSTT; "
            "assert not MlxWhisperSTT().capabilities.streaming",
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_vocabulary_stays_out_of_the_llm_prompt(monkeypatch, tmp_path):
    from eurus.agent import prompts

    (tmp_path / "VOCABULARY.md").write_text("# VOCABULARY\n- Acme\n")
    (tmp_path / "MEMORY.md").write_text("# Memory\n- nota\n")
    monkeypatch.setattr(prompts, "MEMORY_DIR", tmp_path)
    block = "\n\n".join(b.text for b in prompts._build_volatile_tier())
    assert "nota" in block and "Acme" not in block
