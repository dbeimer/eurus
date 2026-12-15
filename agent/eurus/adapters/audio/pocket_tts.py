"""Incremental PCM from the optional, persistent Pocket TTS 3.3.0 Rust binary."""

import asyncio
import contextlib
import os
import re
import signal
import struct
from dataclasses import replace

import aiohttp
from livekit.agents import tts
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS

from eurus.adapters.audio.streaming import (
    BUFFER_CHUNKS as BUFFER_CHUNKS,
)
from eurus.adapters.audio.streaming import (
    MAX_PENDING_CHARS as MAX_PENDING_CHARS,
)
from eurus.adapters.audio.streaming import (
    PCM_CHUNK as PCM_CHUNK,
)
from eurus.adapters.audio.streaming import (
    LocalChunkedStream as PocketChunkedStream,
)
from eurus.adapters.audio.streaming import (
    LocalSynthesizeStream as PocketSynthesizeStream,
)
from eurus.adapters.audio.streaming import (
    segment_cut as segment_cut,
)
from eurus.config.paths import project_path
from eurus.config.settings import pocket_tts_options

PREPARATION_ERROR = (
    "Pocket TTS Rust: no se pudieron preparar modelo/voz. Comprueba binario 3.3.0, "
    "espacio, acceso a pesos y caché; preparación e instalación en docs/pocket-tts.md"
)


class PocketTTS(tts.TTS):
    label = "Pocket TTS"

    def __init__(self, **options):
        super().__init__(
            capabilities=tts.TTSCapabilities(streaming=True), sample_rate=24000, num_channels=1
        )
        self.options = pocket_tts_options(options)
        self._process = None
        self._http = None
        self._logs = None
        self._url = None
        self._ready = None
        self._closed = False
        self._load_lock = asyncio.Lock()
        self._generation_lock = asyncio.Lock()
        self._streams = set()

    @property
    def model(self):
        return self.options["model"]

    @property
    def provider(self):
        return "pocket-tts-rust-local"

    async def _read_logs(self):
        # Consume stderr continuously, without copying prompts/paths into application logs.
        async for line in self._process.stderr:
            address = re.search(rb"Server running on (http://127\.0\.0\.1:\d+)", line)
            if address and not self._ready.done():
                self._ready.set_result(address[1].decode())
        if not self._ready.done():
            self._ready.set_exception(RuntimeError(PREPARATION_ERROR))

    async def load(self):
        async with self._load_lock:
            if self._closed:
                raise RuntimeError("Pocket TTS está cerrado")
            if self._url is not None:
                if self._process.returncode is None:
                    return
                await self._stop()
            binary = project_path(self.options["binary_path"])
            if not binary.is_file() or not os.access(binary, os.X_OK):
                raise RuntimeError("Instala el binario Pocket TTS Rust: docs/pocket-tts.md")
            command = [
                str(binary),
                "serve",
                "--language",
                self.model,
                "--default-voice",
                self.options["voice"],
                "--host",
                "127.0.0.1",
                "--port",
                "0",
            ]
            if self.options["quantize"]:
                command.append("--quantize")
            try:
                self._ready = asyncio.get_running_loop().create_future()
                self._process = await asyncio.create_subprocess_exec(
                    *command,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.PIPE,
                    env=os.environ
                    | {
                        "HF_HOME": str(project_path(self.options["cache_dir"])),
                        "RAYON_NUM_THREADS": str(self.options["cpu_threads"]),
                        "FIRST_CHUNK_LENGTH_SECONDS": "0",
                    },
                )
                self._logs = asyncio.create_task(self._read_logs())
                self._url = await asyncio.wait_for(self._ready, timeout=60)
                self._http = aiohttp.ClientSession(
                    trust_env=False,
                    read_bufsize=PCM_CHUNK * BUFFER_CHUNKS,
                )
                warmup = "Hola." if self.options["language"] == "es" else "Hello."
                warmed = False
                async for _ in self._audio(warmup):
                    warmed = True
                if not warmed:
                    raise RuntimeError(PREPARATION_ERROR)
            except BaseException as exc:
                await self._stop()
                if isinstance(exc, Exception):
                    raise RuntimeError(PREPARATION_ERROR) from exc
                raise

    async def _audio(self, text, timeout=30):
        async with self._generation_lock:
            if (
                self._closed
                or self._url is None
                or self._http is None
                or self._process is None
                or self._process.returncode is not None
            ):
                raise RuntimeError("Pocket TTS no está preparado; vuelve a preparar voz")
            try:
                async with self._http.post(
                    self._url + "/tts",
                    data={"text": text},
                    timeout=aiohttp.ClientTimeout(
                        total=None, sock_connect=timeout, sock_read=timeout
                    ),
                ) as response:
                    if response.status != 200:
                        raise RuntimeError("Pocket TTS rechazó la síntesis; comprueba modelo y voz")
                    header = await response.content.readexactly(44)
                    if (
                        header[:4] != b"RIFF"
                        or header[8:16] != b"WAVEfmt "
                        or header[36:40] != b"data"
                        or struct.unpack("<HHIIHH", header[20:36]) != (1, 1, 24000, 48000, 2, 16)
                    ):
                        raise RuntimeError("Pocket TTS requiere PCM16 mono a 24000 Hz")
                    carry = b""
                    async for chunk in response.content.iter_chunked(PCM_CHUNK):
                        data = carry + chunk
                        even = len(data) // 2 * 2
                        carry = data[even:]
                        if even:
                            yield data[:even]
                    if carry:
                        raise RuntimeError("Pocket TTS entregó una muestra PCM incompleta")
            except (TimeoutError, aiohttp.ClientError, asyncio.IncompleteReadError) as exc:
                raise RuntimeError("Pocket TTS: conexión interrumpida o audio inválido") from exc

    def read_audio(self, text):
        """PCM16/24 kHz mono chunks of one segment, for the reading tool.

        ponytail: the server runs a single voice, so reading uses it; an own reading voice
        when the server takes a voice per request.
        """
        return self._audio(text)

    def stream(self, *, conn_options=DEFAULT_API_CONNECT_OPTIONS):
        if self._closed:
            raise RuntimeError("Pocket TTS está cerrado")
        return PocketSynthesizeStream(tts=self, conn_options=replace(conn_options, max_retry=0))

    def synthesize(self, text, *, conn_options=DEFAULT_API_CONNECT_OPTIONS):
        if self._closed:
            raise RuntimeError("Pocket TTS está cerrado")
        return PocketChunkedStream(
            tts=self, input_text=text, conn_options=replace(conn_options, max_retry=0)
        )

    async def _stop(self):
        if self._http is not None:
            await self._http.close()
            self._http = None
        if self._process is not None:
            if self._process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    self._process.send_signal(signal.SIGINT)
                try:
                    await asyncio.wait_for(self._process.wait(), timeout=3)
                except TimeoutError:
                    with contextlib.suppress(ProcessLookupError):
                        self._process.kill()
                    await self._process.wait()
            self._process = None
        if self._logs is not None:
            self._logs.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._logs
            self._logs = None
        self._url = None

    async def aclose(self):
        async with self._load_lock:
            self._closed = True
            for stream in list(self._streams):
                await stream.aclose()
            await self._stop()
