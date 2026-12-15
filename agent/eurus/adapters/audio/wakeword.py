"""Acoustic "Eurus" detector on openWakeWord (ONNX). Feeds on the session audio, never gates it.

`load()` returns None when the model file is missing or broken; Eurus then wakes on the
transcript alone. A detection only opens WakeState's candidate window; the turn's text
decides (eurus/application/wake.py). See docs/wake-word.md.
"""

import time
from collections.abc import Callable

import numpy as np
from livekit import rtc

from eurus.adapters.observability.logging import logger
from eurus.config.paths import project_path

SAMPLE_RATE = 16000
BLOCK = 1280  # 80 ms at 16 kHz, the chunk openWakeWord scores
SUPPRESS_SECONDS = 1.0  # openWakeWord scores several consecutive blocks high per utterance
BASE_MODELS_DIR = "storage/models/wakeword"


class WakeWordDetector:
    def __init__(
        self,
        model,
        threshold: float,
        on_detect: Callable[[], None],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.model, self.threshold, self.on_detect, self.clock = model, threshold, on_detect, clock
        self._pending = np.zeros(0, dtype=np.int16)
        self._resampler: rtc.AudioResampler | None = None
        self._rate: int | None = None
        self._quiet_until = 0.0

    def _mono16k(self, frame) -> np.ndarray:
        samples = np.frombuffer(frame.data, dtype=np.int16)
        if frame.num_channels > 1:
            samples = samples.reshape(-1, frame.num_channels).mean(axis=1).astype(np.int16)
        if frame.sample_rate == SAMPLE_RATE:
            return samples
        if self._rate != frame.sample_rate:
            self._rate = frame.sample_rate
            self._resampler = rtc.AudioResampler(frame.sample_rate, SAMPLE_RATE, num_channels=1)
        mono = rtc.AudioFrame(samples.tobytes(), frame.sample_rate, 1, len(samples))
        out = self._resampler.push(mono)
        if not out:
            return np.zeros(0, dtype=np.int16)
        return np.concatenate([np.frombuffer(f.data, dtype=np.int16) for f in out])

    def feed(self, frame) -> None:
        """Score one session frame (any rate/channels); calls `on_detect` once per utterance."""
        self._pending = np.concatenate([self._pending, self._mono16k(frame)])
        while len(self._pending) >= BLOCK:
            block, self._pending = self._pending[:BLOCK], self._pending[BLOCK:]
            score = max(self.model.predict(block).values(), default=0.0)
            if score >= self.threshold / 2:
                logger.debug("Wake word | score={:.2f} threshold={}", score, self.threshold)
            now = self.clock()
            if score >= self.threshold and now >= self._quiet_until:
                self._quiet_until = now + SUPPRESS_SECONDS
                self.on_detect()


def load(options: dict, on_detect: Callable[[], None]) -> WakeWordDetector | None:
    """Blocking; run it in a thread. None when disabled or the model file is missing."""
    if not options["enabled"]:
        return None
    path = project_path(options["model_path"])
    if not path.is_file():
        logger.info("Wake word: sin modelo acústico en {}; despierta por texto", path)
        return None
    try:
        # ponytail: openwakeword imports scikit-learn (~1-2 s); three raw onnxruntime sessions
        # would skip it if startup time ever matters (design D7).
        from openwakeword.model import Model
        from openwakeword.utils import download_models
    except ImportError:
        logger.warning(
            "Wake word requiere: uv pip install --python .venv/bin/python "
            "-r requirements-wakeword.txt; despierta por texto (docs/wake-word.md)"
        )
        return None
    base = project_path(BASE_MODELS_DIR)
    # Feature models (melspectrogram, embedding) only; no pretrained phrase matches this name.
    try:
        download_models(model_names=["__none__"], target_directory=str(base))
        model = Model(
            wakeword_models=[str(path)],
            inference_framework="onnx",
            melspec_model_path=str(base / "melspectrogram.onnx"),
            embedding_model_path=str(base / "embedding_model.onnx"),
        )
    except Exception as exc:  # network for the base models, or a broken ONNX file
        logger.warning("Wake word: no carga {} ({}); despierta por texto", path, exc)
        return None
    logger.info("Wake word | model={} threshold={}", path, options["threshold"])
    return WakeWordDetector(model, options["threshold"], on_detect)
