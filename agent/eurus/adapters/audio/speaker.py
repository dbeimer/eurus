"""¿Habla el dueño? Huella de voz CAM++ (3D-Speaker) con sherpa-onnx, en CPU: ~20-70 ms por ventana.

Independiente del STT: la sesión bifurca el audio de entrada (`SessionRuntime.attach_speaker`)
y `SpeakerMeter` puntúa ventanas cortas en un hilo mientras el usuario habla, con una media del
turno que el agente lee al cerrarse el turno. Ver docs/wake-word.md.

`load()` devuelve None si está apagado o falta el modelo o la huella: no se compara nada.
Enrolar (graba tu voz y descarga el modelo si falta):

  uv run python -m eurus.adapters.audio.speaker enroll 40
"""

from __future__ import annotations

import sys
import threading
import time
import urllib.request
from dataclasses import dataclass

import numpy as np
from livekit import rtc

from eurus.adapters.observability.logging import logger
from eurus.config.paths import project_path

MODEL_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/"
    "3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx"
)
SAMPLE_RATE = 16000


def _extractor(model_path):
    import sherpa_onnx

    config = sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(model_path), num_threads=2)
    return sherpa_onnx.SpeakerEmbeddingExtractor(config)


def _embed(extractor, samples: np.ndarray, sample_rate: int) -> np.ndarray:
    stream = extractor.create_stream()
    stream.accept_waveform(sample_rate, samples.astype(np.float32))
    stream.input_finished()
    embedding = np.array(extractor.compute(stream))
    return embedding / np.linalg.norm(embedding)


@dataclass
class SpeakerCheck:
    extractor: object
    voiceprint: np.ndarray
    threshold: float
    filter: bool  # False: solo registra el parecido (calibrar); True: descarta otras voces

    def score(self, frames: list[rtc.AudioFrame]) -> float:
        """Parecido coseno de la frase con la huella del dueño (-1 a 1)."""
        frame = rtc.combine_audio_frames(frames)
        if frame.sample_rate != SAMPLE_RATE:  # sherpa would resample too, printing every phrase
            resampler = rtc.AudioResampler(
                frame.sample_rate, SAMPLE_RATE, num_channels=frame.num_channels
            )
            frame = rtc.combine_audio_frames(resampler.push(frame) + resampler.flush())
        return self.score_samples(_mono(frame))

    def score_samples(self, mono: np.ndarray) -> float:
        """Parecido coseno de audio mono a 16 kHz (float32 en -1..1) con la huella."""
        return float(self.voiceprint @ _embed(self.extractor, mono, SAMPLE_RATE))


def _mono(frame: rtc.AudioFrame) -> np.ndarray:
    samples = np.frombuffer(frame.data, dtype=np.int16).reshape(-1, frame.num_channels)
    return samples.astype(np.float32).mean(axis=1) / 32768.0


START, END, RESET = "start", "end", "reset"  # marcas que la sesión mete entre los frames


class SpeakerMeter:
    """Media del parecido del turno, calculada mientras llega el audio.

    `feed` corre en un hilo con frames y marcas en orden: entre START y END (el VAD de la
    sesión dice que el usuario habla) corta ventanas de WINDOW s y puntúa cada una; al END
    puntúa el resto si llega a MIN_SECONDS. `take` (event loop) entrega la media ponderada por
    duración y la reinicia. RESET (interrupción o cancelación) la vacía.
    """

    WINDOW = 1.5  # s; CAM++ necesita algo más de un segundo para una huella estable
    MIN_SECONDS = 0.5  # restos más cortos no dicen nada
    PREROLL = 0.5  # s antes de START: el VAD avisa tarde y la frase ya empezó
    STALE = 5.0  # s sin ventanas: lo acumulado era de un turno que nunca se cerró

    def __init__(self, check: SpeakerCheck) -> None:
        self.check = check
        self._lock = threading.Lock()
        self._sum = self._seconds = 0.0
        self._last = 0.0  # time.monotonic() de la última ventana
        self._buffer = np.zeros(0, dtype=np.float32)
        self._speaking = False
        self._resampler: rtc.AudioResampler | None = None
        self._rate = 0

    def feed(self, item) -> None:
        """Un frame o una marca, en el orden en que llegaron (lo llama la sesión en un hilo)."""
        if isinstance(item, rtc.AudioFrame):
            self._push(item)
        elif item == RESET:
            self._buffer = self._buffer[:0]
            with self._lock:
                self._sum = self._seconds = 0.0
        elif item == START:
            self._speaking = True  # el buffer ya guarda el preroll
        elif item == END:
            self._speaking = False
            if len(self._buffer) >= self.MIN_SECONDS * SAMPLE_RATE:
                self._score(self._buffer)
            self._buffer = self._buffer[:0]

    def _push(self, frame: rtc.AudioFrame) -> None:
        if frame.sample_rate != SAMPLE_RATE:
            if self._rate != frame.sample_rate:
                self._resampler = rtc.AudioResampler(frame.sample_rate, SAMPLE_RATE, num_channels=1)
                self._rate = frame.sample_rate
            mono = (_mono(frame) * 32767).astype(np.int16)
            mono_frame = rtc.AudioFrame(mono.tobytes(), frame.sample_rate, 1, len(mono))
            chunks = [_mono(f) for f in self._resampler.push(mono_frame)]
        else:
            chunks = [_mono(frame)]
        self._buffer = np.concatenate([self._buffer, *chunks])
        window = int(self.WINDOW * SAMPLE_RATE)
        if not self._speaking:
            self._buffer = self._buffer[-int(self.PREROLL * SAMPLE_RATE) :]
            return
        while len(self._buffer) >= window:
            self._score(self._buffer[:window])
            self._buffer = self._buffer[window:]

    def _score(self, samples: np.ndarray) -> None:
        try:
            score = self.check.score_samples(samples)
        except Exception as exc:  # una ventana rota no apaga la huella de la sesión
            logger.warning("Hablante | ventana sin puntuar | {}", exc)
            return
        seconds = len(samples) / SAMPLE_RATE
        with self._lock:
            self._sum += score * seconds
            self._seconds += seconds
            self._last = time.monotonic()
        logger.debug("Hablante | ventana | parecido={:.2f} | {:.1f} s", score, seconds)

    def take(self) -> float | None:
        """Media del turno (None sin ventanas recientes) y la reinicia."""
        with self._lock:
            fresh = self._seconds and time.monotonic() - self._last <= self.STALE
            score = self._sum / self._seconds if fresh else None
            self._sum = self._seconds = 0.0
        return score

    def owner_turn(self) -> bool:
        """¿Atender este turno? Registra el parecido; solo con `filter` descarta otras voces."""
        score = self.take()
        if score is None:
            return True  # sin audio medido (texto, frase muy corta): no hay con qué decidir
        owner = score >= self.check.threshold
        logger.info("Hablante | turno | parecido={:.2f} {}", score, "dueño" if owner else "otro")
        return owner or not self.check.filter


def load(options: dict | None) -> SpeakerCheck | None:
    options = options or {}
    if not options.get("enabled", False):
        return None
    model = project_path(options["model_path"])
    voiceprint = project_path(options["voiceprint_path"])
    if not model.exists() or not voiceprint.exists():
        logger.warning("Hablante | falta el modelo o la huella; enrola con speaker enroll")
        return None
    try:
        extractor = _extractor(model)
    except Exception as exc:  # roto o sin sherpa-onnx: Eurus sigue sin comparar voces
        logger.warning("Hablante | no se pudo cargar el modelo | {}", exc)
        return None
    logger.info("Hablante | huella cargada | filtro={}", options["filter"])
    return SpeakerCheck(extractor, np.load(voiceprint), options["threshold"], options["filter"])


def enroll(options: dict, seconds: float) -> None:
    import sounddevice as sd

    model = project_path(options["model_path"])
    if not model.exists():
        print("Descargando el modelo CAM++ (28 MB)…")
        model.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(MODEL_URL, model)
    print(f"Habla normal durante {seconds:.0f} s…")
    audio = sd.rec(int(seconds * SAMPLE_RATE), samplerate=SAMPLE_RATE, channels=1, dtype="float32")
    sd.wait()
    voiceprint = project_path(options["voiceprint_path"])
    voiceprint.parent.mkdir(parents=True, exist_ok=True)
    np.save(voiceprint, _embed(_extractor(model), audio[:, 0], SAMPLE_RATE))
    print(f"Huella guardada en {voiceprint}")


if __name__ == "__main__":
    from eurus.config.settings import load_settings

    if sys.argv[1:2] != ["enroll"]:
        sys.exit("uso: python -m eurus.adapters.audio.speaker enroll [segundos]")
    enroll(load_settings().speaker, float(sys.argv[2]) if len(sys.argv) > 2 else 30)
