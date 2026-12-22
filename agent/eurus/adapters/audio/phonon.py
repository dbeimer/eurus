"""Phonon 40M through the optional native ptts runtime."""

import asyncio
import contextlib
import queue
import threading
from dataclasses import replace

import numpy as np
from livekit.agents import tts
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS

from eurus.adapters.audio.streaming import (
    BUFFER_CHUNKS,
    PCM_CHUNK,
    LocalChunkedStream,
    LocalSynthesizeStream,
)
from eurus.config.paths import project_path
from eurus.config.settings import phonon_options

MODEL = "hf://gradium/phonon-40m-multilingual"
LANGUAGES = {"en", "fr", "de", "es", "pt"}
PREPARATION_ERROR = (
    "Phonon: no se pudieron preparar modelo/voz. Comprueba acceso al modelo seleccionado, "
    "aceptación de condiciones en Hugging Face, HF_TOKEN y caché; ver docs/phonon-tts.md"
)


class MissingRuntime(RuntimeError):
    """The optional runtime is not installed: its message is safe and actionable."""


class PhononTTS(tts.TTS):
    label = "Phonon"

    def __init__(self, **options):
        super().__init__(
            capabilities=tts.TTSCapabilities(streaming=True), sample_rate=24000, num_channels=1
        )
        self.options = phonon_options(options)
        self._engine = None
        self._closed = False
        self._load_lock = asyncio.Lock()
        self._generation_lock = asyncio.Lock()
        self._streams = set()
        self._workers = {}
        # Reading tool: optional own voice on this same engine, set before `load`.
        self.reading_voice = None
        self.reading_voice_path = None

    @property
    def model(self):
        if self.options.get("model") == "spanish":
            return "gradium/phonon-40m-es"
        return "gradium/phonon-40m-multilingual"

    @property
    def provider(self):
        return "phonon-mlx-local" if self.options.get("runtime") == "mlx" else "phonon-ptts-local"

    def _open_engine(self, source):
        languages = {"es"} if self.options.get("model") == "spanish" else LANGUAGES
        if self.options.get("runtime") == "mlx":
            try:
                from eurus.adapters.audio.phonon_mlx import MlxPhononEngine

                return MlxPhononEngine(source, languages, self.options["streaming_interval"])
            except ImportError:
                raise MissingRuntime(
                    "Phonon con mlx requiere: uv sync --group mlx-tts; ver docs/phonon-tts.md"
                ) from None
        try:
            import ptts
        except ImportError:
            raise MissingRuntime(
                "Phonon requiere el grupo voice: uv sync; ver docs/phonon-tts.md"
            ) from None
        return ptts.TTS(source, lang=self.options["language"], device="cpu", quant="q8")

    def _load(self):
        source = "hf://" + self.model
        if "model_path" in self.options:
            source = str(project_path(self.options["model_path"]))
        try:
            engine = self._open_engine(source)
            languages = {"es"} if self.options.get("model") == "spanish" else LANGUAGES
            if engine.sample_rate != 24000 or set(engine.languages) != languages:
                raise ValueError("checkpoint incompatible")
            voice = self.options.get("voice")
            if "voice_path" in self.options:
                engine.add_voice(voice, str(project_path(self.options["voice_path"])))
            if self.reading_voice_path:
                engine.add_voice(self.reading_voice, str(project_path(self.reading_voice_path)))
            if self.reading_voice is not None and self.reading_voice not in engine.voices:
                raise ValueError("voz de lectura ausente del checkpoint")
            if not engine.voices or (voice is not None and voice not in engine.voices):
                raise ValueError("voz ausente del checkpoint")
            return engine
        except MissingRuntime:
            raise
        except Exception:
            # Native errors may contain URLs, paths or authentication details.
            raise RuntimeError(PREPARATION_ERROR) from None

    async def load(self):
        async with self._load_lock:
            if self._closed:
                raise RuntimeError("Phonon está cerrado")
            if self._engine is None:
                loading = asyncio.create_task(asyncio.to_thread(self._load))
                try:
                    self._engine = await asyncio.shield(loading)
                except asyncio.CancelledError:
                    # Do not abandon a native loader when its owner is cancelled.
                    with contextlib.suppress(Exception):
                        await loading
                    raise

    async def _audio(self, text, timeout=30, voice=None):
        async with self._generation_lock:
            if self._closed or self._engine is None:
                raise RuntimeError("Phonon no está preparado; vuelve a preparar voz")
            chunks = queue.Queue(maxsize=BUFFER_CHUNKS)
            stop = threading.Event()
            wake = asyncio.Event()
            loop = asyncio.get_running_loop()
            engine = self._engine

            def produce():
                try:
                    with engine.stream(text, voice=voice or self.options.get("voice")) as audio:
                        for samples in audio:
                            if stop.is_set():
                                return
                            samples = np.asarray(samples, dtype=np.float32)
                            if samples.ndim != 1:
                                raise ValueError("audio no mono")
                            for offset in range(0, len(samples), PCM_CHUNK // 2):
                                block = np.nan_to_num(samples[offset : offset + PCM_CHUNK // 2])
                                pcm = (np.clip(block, -1, 1) * 32767).astype("<i2").tobytes()
                                while not stop.is_set():
                                    try:
                                        chunks.put(pcm, timeout=0.05)
                                    except queue.Full:
                                        continue
                                    loop.call_soon_threadsafe(wake.set)
                                    break
                                if stop.is_set():
                                    return
                except Exception:
                    raise RuntimeError(
                        "Phonon: falló la síntesis o el formato de audio; ver docs/phonon-tts.md"
                    ) from None
                finally:
                    loop.call_soon_threadsafe(wake.set)

            worker = asyncio.create_task(asyncio.to_thread(produce))
            worker.add_done_callback(lambda _: wake.set())
            self._workers[worker] = stop
            try:
                while not self._closed:
                    wake.clear()
                    try:
                        pcm = chunks.get_nowait()
                    except queue.Empty:
                        if worker.done():
                            await worker
                            break
                        await asyncio.wait_for(wake.wait(), timeout=timeout)
                    else:
                        yield pcm
            except TimeoutError:
                raise RuntimeError("Phonon: tiempo de espera de audio agotado") from None
            finally:
                stop.set()
                try:
                    await asyncio.shield(worker)
                finally:
                    self._workers.pop(worker, None)

    def read_audio(self, text):
        """PCM16/24 kHz mono chunks of one segment, for the reading tool: same engine and
        generation lock as Eurus's voice, with the reading voice when one is configured."""
        return self._audio(text, voice=self.reading_voice)

    def stream(self, *, conn_options=DEFAULT_API_CONNECT_OPTIONS):
        if self._closed:
            raise RuntimeError("Phonon está cerrado")
        return LocalSynthesizeStream(tts=self, conn_options=replace(conn_options, max_retry=0))

    def synthesize(self, text, *, conn_options=DEFAULT_API_CONNECT_OPTIONS):
        if self._closed:
            raise RuntimeError("Phonon está cerrado")
        return LocalChunkedStream(
            tts=self, input_text=text, conn_options=replace(conn_options, max_retry=0)
        )

    async def aclose(self):
        self._closed = True
        async with self._load_lock:
            for stop in self._workers.values():
                stop.set()
            for stream in list(self._streams):
                await stream.aclose()
            if self._workers:
                await asyncio.gather(*list(self._workers), return_exceptions=True)
            self._engine = None
