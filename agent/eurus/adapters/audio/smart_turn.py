"""End of turn with Pipecat's Smart Turn v3: does the sentence *sound* finished? (BSD-2, ~8 MB).

Plugged into LiveKit as its local audio detector (same seam as turn-detector-v1-mini): LiveKit
feeds the turn's audio, asks for a prediction after ~200 ms of VAD silence and flushes at the
turn's end. The model hears the last 8 s, so the buffer is 8 s instead of mini's 1.2 s.
Preprocessing follows pipecat's local_smart_turn_v3 (zeros padded in front, Whisper log-mel).
"""

from __future__ import annotations

import urllib.request
from pathlib import Path

import numpy as np
from livekit.agents import inference, utils
from livekit.agents.inference.eot.base import _BaseStreamingTurnDetectorStream
from livekit.agents.inference.eot.transports import _LocalTransport
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS
from loguru import logger

from eurus.config.paths import project_path

RATE = 16000
WINDOW = 8 * RATE
URL = "https://huggingface.co/pipecat-ai/smart-turn-v3/resolve/main/smart-turn-v3.2-cpu.onnx"
PATH = project_path("storage/models/smart-turn/smart-turn-v3.2-cpu.onnx")
_HANN = np.hanning(401)[:-1].astype(np.float32)  # periodic, n_fft=400 like Whisper


def _mel_filters() -> np.ndarray:
    import mlx_whisper  # already a voice dependency; ships Whisper's 80-band filters

    return np.load(Path(mlx_whisper.__file__).parent / "assets/mel_filters.npz")["mel_80"]


_MEL = _mel_filters()


def features(pcm: np.ndarray) -> np.ndarray:
    """int16 PCM at 16 kHz -> (1, 80, 800) Whisper log-mel of the last 8 s."""
    x = pcm[-WINDOW:].astype(np.float32) / 32768
    x = np.pad(x, (WINDOW - len(x), 0))
    x = (x - x.mean()) / np.sqrt(x.var() + 1e-7)
    frames = np.lib.stride_tricks.sliding_window_view(np.pad(x, 200, mode="reflect"), 400)
    power = np.abs(np.fft.rfft(frames[::160][:-1] * _HANN, axis=1)) ** 2
    log = np.log10(np.maximum(_MEL @ power.T, 1e-10))
    log = np.maximum(log, log.max() - 8)
    return ((log + 4) / 4)[None].astype(np.float32)


class SmartTurn:
    def __init__(self, path: Path = PATH) -> None:
        import onnxruntime as ort

        if not path.exists():
            logger.info("Downloading Smart Turn v3.2 | {}", path)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".part")
            urllib.request.urlretrieve(URL, tmp)
            tmp.rename(path)
        so = ort.SessionOptions()
        so.inter_op_num_threads = so.intra_op_num_threads = 1
        self._session = ort.InferenceSession(str(path), so, providers=["CPUExecutionProvider"])

    def predict(self, pcm: np.ndarray) -> float:
        """Probability that the turn is complete."""
        out = self._session.run(None, {"input_features": features(pcm)})[0]
        p = float(out.reshape(-1)[0])
        logger.info("Smart Turn | p={:.2f} | {:.1f} s of audio", p, len(pcm) / RATE)
        return p


class _Transport(_LocalTransport):
    # ponytail: reuses LiveKit's private local transport (thread, stale-request handling);
    # only the buffer length and the model change. Re-check on a LiveKit upgrade.
    def __init__(self, model: SmartTurn) -> None:
        self._buf = utils.AudioArrayBuffer(buffer_size=WINDOW, sample_rate=RATE)
        self._eot = model
        self._stream_ref = None
        self._tasks = set()


class SmartTurnDetector(inference.TurnDetector):
    """`turn_detection: smart_turn`. Below `threshold` Eurus waits up to endpointing.max_delay."""

    def __init__(self, threshold: float = 0.6) -> None:
        super().__init__(version="v1-mini", unlikely_threshold=threshold)
        self._smart = SmartTurn()
        logger.info("Smart Turn | threshold={:.2f}", threshold)  # with each `p`: who waited

    @property
    def model(self) -> str:
        return "smart-turn-v3.2"

    @property
    def provider(self) -> str:
        return "pipecat"

    def _warn_threshold_override(self) -> None:
        pass  # mini's calibrated thresholds don't apply to this model

    def stream(self, *, conn_options=DEFAULT_API_CONNECT_OPTIONS):
        return _BaseStreamingTurnDetectorStream(
            detector=self, opts=self._opts, transport=_Transport(self._smart)
        )
