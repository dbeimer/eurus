"""Streaming STT through a local WhisperLiveKit server (SimulStreaming); LiveKit owns turns.

The server's native WebSocket (`/asr`, server started with `--pcm-input`) takes 16 kHz mono
PCM and sends the whole transcript so far on every update: committed `lines` plus the
`buffer_transcription` still being decoded. It has no per-utterance flush: an empty frame
drains the audio and ends the session (`ready_to_stop`). So one connection is one utterance:
LiveKit's flush at the end of speech sends the empty frame and the drained text becomes the
final transcript; the next audio frame opens a new connection. See docs/whisperlivekit-stt.md.
(The Deepgram-compatible `/v1/listen` splits words into sub-word fragments and drops the
spacing that would join them again: "factur" + "ate.")
"""

import asyncio
import contextlib
import json
from dataclasses import replace
from urllib.parse import urlencode

import aiohttp
import numpy as np
from livekit import rtc
from livekit.agents import APIConnectionError, stt
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS, NOT_GIVEN

from eurus.adapters.audio.mlx_whisper import initial_prompt
from eurus.config.settings import whisperlivekit_options

ERROR = "WhisperLiveKit: comprueba que el servidor esté en marcha; ver docs/whisperlivekit-stt.md"
RATE = 16000


class WhisperLiveKitSTT(stt.STT):
    def __init__(self, **options):
        super().__init__(
            capabilities=stt.STTCapabilities(
                streaming=True, interim_results=True, offline_recognize=False, manual_flush=True
            )
        )
        self.options = whisperlivekit_options(options)
        self._client = None
        self._streams = set()
        self._closed = False

    @property
    def model(self):
        return f"{self.options['backend']}/{self.options['model']}"

    @property
    def provider(self):
        return "whisperlivekit-local"

    async def load(self):
        """The server is started by hand (it owns the model); this only checks it matches."""
        if self._closed:
            raise RuntimeError("WhisperLiveKit está cerrado")
        if self._client is not None:
            return
        client = aiohttp.ClientSession(
            trust_env=False, timeout=aiohttp.ClientTimeout(total=self.options["timeout_seconds"])
        )
        base = self.options["base_url"]
        try:
            async with client.get(base + "/health", allow_redirects=False) as r:
                r.raise_for_status()
                ready = (await r.json()).get("ready") is True
            async with client.get(base + "/v1/models", allow_redirects=False) as r:
                r.raise_for_status()
                served = [m.get("id") for m in (await r.json()).get("data", [])]
        except BaseException as exc:
            await client.close()
            if isinstance(exc, asyncio.CancelledError):
                raise
            raise RuntimeError(ERROR) from None
        if not ready or self.model not in served:
            await client.close()
            raise RuntimeError(
                f"WhisperLiveKit sirve {', '.join(map(str, served)) or 'nada'} y la configuración "
                f"pide {self.model}: arranca el servidor con ese backend y modelo"
            )
        self._client = client

    async def _recognize_impl(self, buffer, *, language=NOT_GIVEN, conn_options):
        raise NotImplementedError("WhisperLiveKit requiere stream(); no admite batch")

    def stream(self, *, language=NOT_GIVEN, conn_options=DEFAULT_API_CONNECT_OPTIONS):
        if self._closed or self._client is None:
            raise RuntimeError("WhisperLiveKit no está preparado; vuelve a preparar voz")
        stream = WhisperLiveKitStream(
            stt=self,
            language=language if isinstance(language, str) else self.options["language"],
            conn_options=replace(conn_options, max_retry=0),
        )
        self._streams.add(stream)
        stream._task.add_done_callback(lambda _: self._streams.discard(stream))
        return stream

    async def aclose(self):
        self._closed = True
        try:
            for stream in list(self._streams):
                await stream.aclose()
        finally:
            if self._client is not None:
                await self._client.close()
                self._client = None


class _Utterance:
    """One connection: the server's latest view of what was said since it opened."""

    def __init__(self, ws, stream):
        self.ws, self.stream = ws, stream
        self.text = ""
        self.reader = asyncio.create_task(self._read())

    async def _read(self):
        async for message in self.ws:
            if message.type != aiohttp.WSMsgType.TEXT:
                break  # closed: drained, or 60 s without audio (the next frame reopens)
            event = json.loads(message.data)
            kind = event.get("type")
            if kind == "error" or event.get("status") == "error":
                raise ValueError("error del servidor")
            if kind == "config":
                if not event.get("useAudioWorklet"):  # it expects WebM, not raw PCM
                    raise ValueError("servidor sin --pcm-input")
            elif kind == "ready_to_stop":
                break
            elif kind is None and "lines" in event:
                lines = [line["text"] for line in event["lines"] if line.get("speaker") != -2]
                text = " ".join(" ".join((*lines, event.get("buffer_transcription", ""))).split())
                if text and text != self.text:
                    self.text = text
                    self.stream._emit(stt.SpeechEventType.INTERIM_TRANSCRIPT, text)

    async def send(self, pcm: bytes):
        if self.reader.done():
            await self.reader  # surfaces a server error; else the server closed: reopen
            raise ConnectionResetError
        await self.ws.send_bytes(pcm)

    async def finish(self, timeout: float) -> str:
        """An empty frame: the server transcribes what is left and says `ready_to_stop`."""
        with contextlib.suppress(ConnectionResetError):
            await self.ws.send_bytes(b"")
        try:
            async with asyncio.timeout(timeout):
                await self.reader
        finally:
            await self.ws.close()
        return self.text

    async def abort(self):
        self.reader.cancel()
        await asyncio.gather(self.reader, return_exceptions=True)
        await self.ws.close()


class WhisperLiveKitStream(stt.RecognizeStream):
    def __init__(self, *, stt, language, conn_options):
        self.language = language
        super().__init__(stt=stt, conn_options=conn_options, sample_rate=RATE)

    def flush(self):
        super().flush()
        self._resampler = None  # a drained resampler must not replay padding (as in Nemotron)

    def push_frame(self, frame):
        if frame.num_channels == 2:
            stereo = np.frombuffer(frame.data, dtype=np.int16).reshape(-1, 2)
            mono = stereo.mean(axis=1).astype(np.int16)
            frame = rtc.AudioFrame(mono.tobytes(), frame.sample_rate, 1, len(mono))
        super().push_frame(frame)

    def _emit(self, kind, text):
        self._event_ch.send_nowait(
            stt.SpeechEvent(
                type=kind, alternatives=[stt.SpeechData(language=self.language, text=text)]
            )
        )

    async def _connect(self) -> _Utterance:
        options = self._stt.options
        # Same bias as batch Whisper: base prompt plus VOCABULARY.md, re-read per utterance.
        context = initial_prompt(options["prompt"])
        query = urlencode({"language": self.language, **({"context": context} if context else {})})
        url = options["base_url"].replace("http://", "ws://", 1) + "/asr?" + query
        ws = await self._stt._client.ws_connect(url, max_msg_size=1 << 20, heartbeat=15)
        return _Utterance(ws, self)

    async def _run(self):
        utterance = None
        timeout = self._stt.options["timeout_seconds"]
        try:
            async for frame in self._input_ch:
                if isinstance(frame, self._FlushSentinel):
                    if utterance is not None:
                        current, utterance = utterance, None
                        if text := await current.finish(timeout):
                            self._emit(stt.SpeechEventType.FINAL_TRANSCRIPT, text)
                    continue
                for _ in range(2):  # the server closes after 60 s without audio: reopen once
                    if utterance is None:
                        utterance = await self._connect()
                    try:
                        await utterance.send(frame.data.cast("B").tobytes())
                        break
                    except ConnectionResetError:
                        await utterance.abort()
                        utterance = None
        except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError):
            raise APIConnectionError(ERROR, retryable=False) from None
        finally:
            if utterance is not None:
                await utterance.abort()
