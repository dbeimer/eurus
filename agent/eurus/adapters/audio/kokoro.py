"""Local Kokoro synthesis exposed as a LiveKit TTS component."""

import asyncio
import shutil
import tempfile
import threading
import urllib.request
import uuid
from pathlib import Path

import numpy as np
from livekit.agents import tts
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS, APIConnectOptions
from loguru import logger

from eurus.config.paths import project_path

MODEL_RELEASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1"
MODEL_FILE = "kokoro-v1.0.onnx"
VOICES_FILE = "voices-v1.0.bin"


def download_asset(root: Path, filename: str) -> Path:
    destination = root / filename
    if destination.is_file() and destination.stat().st_size:
        return destination
    root.mkdir(parents=True, exist_ok=True)
    logger.info("Kokoro | descargando {} en {}", filename, root)
    # Only completed downloads become model files; a failed attempt can be retried.
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=root, suffix=".part", delete=False) as target:
            temporary = Path(target.name)
            with urllib.request.urlopen(f"{MODEL_RELEASE}/{filename}", timeout=60) as source:
                shutil.copyfileobj(source, target)
            if target.tell() == 0:
                raise RuntimeError(f"Descarga vacía de Kokoro: {filename}")
        temporary.replace(destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return destination


class LocalKokoroTTS(tts.TTS):
    def __init__(
        self,
        *,
        voice="ef_dora",
        language="es",
        speed=1.0,
        download_root="storage/models/kokoro",
        cpu_threads=2,
    ):
        super().__init__(
            capabilities=tts.TTSCapabilities(streaming=False), sample_rate=24000, num_channels=1
        )
        if not 0.5 <= speed <= 2.0:
            raise ValueError("Kokoro speed debe estar entre 0.5 y 2.0")
        if not isinstance(cpu_threads, int) or cpu_threads < 1:
            raise ValueError("Kokoro cpu_threads debe ser un entero positivo")
        try:
            import onnxruntime
            from kokoro_onnx import Kokoro
        except ImportError as exc:
            raise RuntimeError(
                "Kokoro local requiere el grupo voice: uv sync (sin --no-default-groups)"
            ) from exc
        self.download_root = project_path(download_root)
        self._kokoro_class = Kokoro
        self._ort = onnxruntime
        self._voice = voice
        self._language = language
        self._speed = speed
        self._cpu_threads = cpu_threads
        self._engine = None
        self._lock = threading.Lock()

    @property
    def model(self):
        return "kokoro-v1.0"

    @property
    def provider(self):
        return "kokoro-onnx-local"

    def _load(self):
        if self._engine is not None:
            return
        model = download_asset(self.download_root, MODEL_FILE)
        voices = download_asset(self.download_root, VOICES_FILE)
        options = self._ort.SessionOptions()
        options.intra_op_num_threads = self._cpu_threads
        options.inter_op_num_threads = 1
        session = self._ort.InferenceSession(
            str(model), sess_options=options, providers=["CPUExecutionProvider"]
        )
        engine = self._kokoro_class.from_session(session, str(voices))
        if self._voice not in engine.get_voices():
            raise ValueError(f"Voz Kokoro no disponible: {self._voice}")
        self._engine = engine
        logger.info(
            "Kokoro | voice={} language={} cpu_threads={} models={}",
            self._voice,
            self._language,
            self._cpu_threads,
            self.download_root,
        )

    def _load_locked(self):
        with self._lock:
            self._load()

    async def load(self):
        await asyncio.to_thread(self._load_locked)

    def _generate(self, text):
        # A cancelled utterance may finish inference in its thread. Serialize the next one.
        with self._lock:
            self._load()
            samples, rate = self._engine.create(
                text, voice=self._voice, speed=self._speed, lang=self._language
            )
            if rate != self.sample_rate:
                raise RuntimeError(f"Frecuencia Kokoro inesperada: {rate}")
            samples = np.nan_to_num(np.asarray(samples, dtype=np.float32))
            return (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes()

    def synthesize(
        self, text: str, *, conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS
    ) -> tts.ChunkedStream:
        return KokoroChunkedStream(tts=self, input_text=text, conn_options=conn_options)


class KokoroChunkedStream(tts.ChunkedStream):
    async def _run(self, output_emitter: tts.AudioEmitter) -> None:
        output_emitter.initialize(
            request_id=uuid.uuid4().hex,
            sample_rate=self._tts.sample_rate,
            num_channels=1,
            mime_type="audio/pcm",
            frame_size_ms=20,
        )
        pcm = await asyncio.to_thread(self._tts._generate, self.input_text)
        output_emitter.push(pcm)
        output_emitter.flush()
