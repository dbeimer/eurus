"""Whisper on Apple Silicon through MLX (Metal). Batch recognition; LiveKit owns turns."""

import asyncio
import threading
from pathlib import Path

import numpy as np
from livekit import rtc
from livekit.agents import stt
from livekit.agents.types import NOT_GIVEN, APIConnectOptions, NotGivenOr
from livekit.agents.utils import AudioBuffer

from eurus.adapters.observability.logging import logger
from eurus.config.paths import MEMORY_DIR, project_path
from eurus.config.settings import mlx_whisper_options

PREPARATION_ERROR = (
    "MLX Whisper: no se pudo descargar o cargar el modelo. Comprueba red, espacio y caché; "
    "ver docs/mlx-whisper-stt.md"
)

# ponytail: Whisper keeps ~224 prompt tokens; newest terms win, a smarter pick if it grows.
MAX_VOCABULARY = 60


def vocabulary_terms():
    """VOCABULARY.md terms (memory tool), newest last; re-read on each call so edits apply at
    once. Shared by every local STT that can bias towards names (Whisper prompt, Nemotron)."""
    path = MEMORY_DIR / "VOCABULARY.md"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    terms = [line[2:].strip() for line in lines if line.startswith("- ") and line[2:].strip()]
    return terms[-MAX_VOCABULARY:]


def initial_prompt(base):
    """Config context plus VOCABULARY.md terms, re-read per utterance so edits apply at once."""
    terms = vocabulary_terms()
    names = f"Nombres que usamos: {', '.join(terms)}." if terms else ""
    return " ".join(part for part in (base, names) if part) or None


class MlxWhisperSTT(stt.STT):
    def __init__(self, **options):
        super().__init__(capabilities=stt.STTCapabilities(streaming=False, interim_results=False))
        self.options = mlx_whisper_options(options)
        self.download_root = project_path(self.options["download_root"])
        self._runtime = None
        self._model_path = None
        self._lock = threading.Lock()

    @property
    def model(self):
        return self.options["model"]

    @property
    def provider(self):
        return "mlx-whisper-local"

    async def load(self):
        await asyncio.to_thread(self._load)

    def _load(self):
        with self._lock:
            if self._model_path is not None:
                return
            try:
                import mlx_whisper
                from huggingface_hub import snapshot_download
            except ImportError:
                raise RuntimeError(
                    "MLX Whisper requiere el grupo voice: uv sync; ver docs/mlx-whisper-stt.md"
                ) from None
            model = self.options["model"]
            # ponytail: mlx-community published turbo (and its quantized builds) without "-mlx".
            turbo = model.startswith("large-v3-turbo")
            repo = f"mlx-community/whisper-{model}" + ("" if turbo else "-mlx")
            logger.info(
                "MLX Whisper | model={} cache={}", self.options["model"], self.download_root
            )
            try:
                path = snapshot_download(repo, cache_dir=str(self.download_root))
                # Newer builds (turbo-8bit) name the weights model.safetensors; mlx_whisper
                # only looks for weights.safetensors / weights.npz.
                weights = Path(path) / "weights.safetensors"
                if not weights.exists() and (Path(path) / "model.safetensors").exists():
                    weights.symlink_to("model.safetensors")
                # Pay model load and Metal compilation before the microphone opens.
                mlx_whisper.transcribe(
                    np.zeros(8000, dtype=np.float32), path_or_hf_repo=path, verbose=None
                )
            except Exception:
                # Hub errors may contain URLs, tokens or local paths.
                raise RuntimeError(PREPARATION_ERROR) from None
            self._runtime, self._model_path = mlx_whisper, path

    async def aclose(self):
        await asyncio.to_thread(self._unload)
        await super().aclose()

    def _unload(self):
        """Drop the weights: mlx_whisper keeps the last model in a class-level holder, so
        without this a provider change leaves the old model in unified memory."""
        with self._lock:
            runtime, self._runtime, self._model_path = self._runtime, None, None
        if runtime is None:
            return
        import sys

        holder = getattr(sys.modules.get("mlx_whisper.transcribe"), "ModelHolder", None)
        if holder is not None:
            holder.model = holder.model_path = None
        try:
            import mlx.core as mx

            mx.clear_cache()
        except ImportError:
            pass

    def _transcribe(self, buffer, language):
        with self._lock:
            if self._model_path is None:
                raise RuntimeError("MLX Whisper no está preparado; vuelve a preparar voz")
            frame = rtc.combine_audio_frames(buffer)
            samples = np.frombuffer(frame.data, dtype=np.int16).reshape(-1, frame.num_channels)
            mono = samples.astype(np.float32).mean(axis=1) / 32768.0
            if frame.sample_rate != 16000:
                mono_frame = rtc.AudioFrame(
                    data=(mono * 32767).astype(np.int16).tobytes(),
                    sample_rate=frame.sample_rate,
                    num_channels=1,
                    samples_per_channel=len(mono),
                )
                resampler = rtc.AudioResampler(frame.sample_rate, 16000, num_channels=1)
                frames = resampler.push(mono_frame) + resampler.flush()
                mono = (
                    np.frombuffer(rtc.combine_audio_frames(frames).data, dtype=np.int16).astype(
                        np.float32
                    )
                    / 32768.0
                )
            try:
                result = self._runtime.transcribe(
                    mono,
                    path_or_hf_repo=self._model_path,
                    language=None if language == "auto" else language,
                    fp16=True,
                    temperature=0.0,
                    condition_on_previous_text=False,
                    initial_prompt=initial_prompt(self.options["prompt"]),
                    verbose=None,  # False still prints a tqdm progress bar.
                )
            except Exception:
                raise RuntimeError(
                    "MLX Whisper: falló la transcripción; ver docs/mlx-whisper-stt.md"
                ) from None
            text = str(result.get("text", "")).strip()
            detected = result.get("language") or (language if language != "auto" else "")
            return stt.SpeechEvent(
                type=stt.SpeechEventType.FINAL_TRANSCRIPT,
                alternatives=[stt.SpeechData(language=str(detected), text=text)],
            )

    async def _recognize_impl(
        self,
        buffer: AudioBuffer,
        *,
        language: NotGivenOr[str] = NOT_GIVEN,
        conn_options: APIConnectOptions,
    ) -> stt.SpeechEvent:
        selected = language if isinstance(language, str) else self.options["language"]
        return await asyncio.to_thread(self._transcribe, buffer, selected)
