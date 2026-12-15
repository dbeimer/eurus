"""Local NeMo-Speech.cpp v0.3.0 realtime transcription; LiveKit owns turn detection."""

import asyncio
import json
from array import array
from dataclasses import replace
from urllib.parse import urlsplit

import aiohttp
from livekit import rtc
from livekit.agents import APIConnectionError, stt
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS, NOT_GIVEN

from eurus.adapters.audio.mlx_whisper import vocabulary_terms
from eurus.config.paths import project_path
from eurus.config.settings import nemotron_options

ERROR = (
    "Nemotron local: comprueba servidor, modelo streaming y configuración; ver docs/nemotron-stt.md"
)
TRANSCRIPT = "conversation.item.input_audio_transcription."


class LocalNemotronSTT(stt.STT):
    def __init__(self, *, manage_server=False, **options):
        super().__init__(
            capabilities=stt.STTCapabilities(
                streaming=True, interim_results=True, offline_recognize=False, manual_flush=True
            )
        )
        self.options = nemotron_options(options)
        self._client = None
        self._streams = set()
        self._closed = False
        self._model = "unknown"
        self._manage_server = manage_server
        self._process = None

    @property
    def model(self):
        return self._model

    @property
    def provider(self):
        return "nemo-speech-local"

    async def load(self):
        if self._closed:
            raise RuntimeError("Nemotron está cerrado")
        if self._client is not None:
            return

        async def reject_redirect(session, context, params):
            raise aiohttp.ClientError("redirección no permitida")

        trace = aiohttp.TraceConfig()
        trace.on_request_redirect.append(reject_redirect)
        client = aiohttp.ClientSession(
            trust_env=False,
            timeout=aiohttp.ClientTimeout(total=self.options["timeout_seconds"]),
            trace_configs=[trace],
        )
        try:
            if self._manage_server:
                url = urlsplit(self.options["base_url"])
                self._process = await asyncio.create_subprocess_exec(
                    str(project_path("storage/bin/nemo-speech-metal/bin/nemo-speech")),
                    "serve",
                    "--asr-model",
                    str(
                        project_path(
                            "storage/models/nemotron/nemotron-3.5-asr-streaming-0.6b.q8_0.gguf"
                        )
                    ),
                    "--backend",
                    "metal",
                    "--host",
                    url.hostname,
                    "--port",
                    str(url.port),
                    "--no-ui",
                    "--asr.endpointing.enable=false",
                    f"--asr.streaming.rnnt_right_context={self.options['right_context']}",
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                async with asyncio.timeout(self.options["timeout_seconds"]):
                    while True:
                        if self._process.returncode is not None:
                            raise RuntimeError("Nemotron terminó durante el arranque")
                        try:
                            async with client.get(
                                self.options["base_url"] + "/ready", allow_redirects=False
                            ) as r:
                                if r.status == 200 and (await r.json()).get("ready") is True:
                                    break
                        except aiohttp.ClientConnectionError:
                            pass
                        await asyncio.sleep(0.1)
            async with client.get(self.options["base_url"] + "/ready", allow_redirects=False) as r:
                r.raise_for_status()
                ready = await r.json()
                if ready.get("ready") is not True or "asr" not in ready.get("capabilities", []):
                    raise ValueError("ASR no preparado")
            async with client.get(
                self.options["base_url"] + "/v1/models", allow_redirects=False
            ) as r:
                r.raise_for_status()
                models = (await r.json())["data"]
                model = next(m for m in models if m.get("capability") == "transcription")
                if model.get("streaming") is not True or not isinstance(model.get("id"), str):
                    raise ValueError("ASR incompatible")
                self._model = model["id"]
        except BaseException as exc:
            await client.close()
            await self._stop_server()
            if isinstance(exc, asyncio.CancelledError):
                raise
            raise RuntimeError(ERROR) from None
        self._client = client

    async def _recognize_impl(self, buffer, *, language=NOT_GIVEN, conn_options):
        raise NotImplementedError("Nemotron requiere stream(); no admite reconocimiento batch")

    def stream(self, *, language=NOT_GIVEN, conn_options=DEFAULT_API_CONNECT_OPTIONS):
        if self._closed or self._client is None:
            raise RuntimeError("Nemotron no está preparado; vuelve a preparar voz")
        stream = NemotronStream(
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
            await self._stop_server()

    async def _stop_server(self):
        process, self._process = self._process, None
        if process is None:
            return
        if process.returncode is None:
            try:
                process.terminate()
            except ProcessLookupError:
                pass
        try:
            await asyncio.wait_for(process.wait(), 5)
        except TimeoutError:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.wait()


class NemotronStream(stt.RecognizeStream):
    def __init__(self, *, stt, language, conn_options):
        self.language = language
        self._pending_events = 0
        super().__init__(stt=stt, conn_options=conn_options, sample_rate=16000)

    async def __anext__(self):
        event = await super().__anext__()
        self._pending_events -= 1
        return event

    def flush(self):
        super().flush()
        # A drained Sox resampler must not replay padding on a second flush/end_input.
        self._resampler = None

    def push_frame(self, frame):
        if frame.num_channels not in (1, 2) or not 0 < frame.duration <= 1:
            raise ValueError("Nemotron: usa audio mono/estéreo en bloques de hasta un segundo")
        if self._input_ch._queued_duration + frame.duration > 5:
            raise APIConnectionError("Nemotron: audio pendiente supera 5 segundos", retryable=False)
        if frame.num_channels == 2:
            samples = frame.data
            mono = array(
                "h", ((samples[i] + samples[i + 1]) // 2 for i in range(0, len(samples), 2))
            )
            frame = rtc.AudioFrame(mono.tobytes(), frame.sample_rate, 1, len(mono))
        super().push_frame(frame)

    async def _run(self):
        tasks = []
        timeout = self._stt.options["timeout_seconds"]
        try:
            async with self._stt._client.ws_connect(
                self._stt.options["base_url"] + "/v1/audio/transcriptions/realtime",
                max_msg_size=65536,
                heartbeat=15,
            ) as ws:

                async def receive():
                    async with asyncio.timeout(timeout):
                        message = await ws.receive()
                    if message.type != aiohttp.WSMsgType.TEXT:
                        raise ValueError("conexión cerrada o mensaje no JSON")
                    event = json.loads(message.data)
                    if not isinstance(event, dict) or not isinstance(event.get("type"), str):
                        raise ValueError("evento inválido")
                    if event["type"] == "error":
                        raise ValueError("error del servidor")
                    return event

                if (await receive())["type"] != "session.created":
                    raise ValueError("handshake inválido")
                session = {"sample_rate": 16000, "language": self.language}
                boost, terms = self._stt.options["hotword_boost"], vocabulary_terms()
                if boost and terms:
                    # ponytail: v0.3.0 accepts this but the transcript does not change
                    # (docs/nemotron-stt.md); sent so a runtime that honours it needs no change.
                    session["speech_contexts"] = [{"phrases": terms, "boost": boost}]
                await ws.send_json({"type": "session.update", "session": session})
                if (await receive())["type"] != "session.updated":
                    raise ValueError("configuración no confirmada")
                committed = asyncio.Event()
                partial = ""
                last_event_id = None

                async def read_events():
                    nonlocal partial, last_event_id
                    while True:
                        # Idle microphones need no events; commits have their own timeout.
                        message = await ws.receive()
                        if message.type != aiohttp.WSMsgType.TEXT:
                            raise ValueError("conexión cerrada o mensaje no JSON")
                        event = json.loads(message.data)
                        if not isinstance(event, dict):
                            raise ValueError("evento inválido")
                        kind = event.get("type")
                        if kind == "error":
                            raise ValueError("error del servidor")
                        event_id = event.get("event_id")
                        if event_id is not None and event_id == last_event_id:
                            continue
                        last_event_id = event_id
                        if kind == "input_audio_buffer.committed":
                            committed.set()
                        elif kind in (TRANSCRIPT + "delta", TRANSCRIPT + "completed"):
                            final = kind.endswith(".completed")
                            text = event.get("transcript" if final else "delta")
                            if not isinstance(text, str):
                                raise ValueError("texto inválido")
                            partial = text if final else partial + text
                            if len(partial) > 65536:
                                raise ValueError("transcripción demasiado larga")
                            if partial.strip():
                                if self._pending_events >= 128:
                                    raise ValueError("demasiados eventos pendientes")
                                self._pending_events += 1
                                self._event_ch.send_nowait(
                                    stt.SpeechEvent(
                                        type=(
                                            stt.SpeechEventType.FINAL_TRANSCRIPT
                                            if final
                                            else stt.SpeechEventType.INTERIM_TRANSCRIPT
                                        ),
                                        alternatives=[
                                            stt.SpeechData(language=self.language, text=partial)
                                        ],
                                    )
                                )
                            if final:
                                partial = ""
                        else:
                            raise ValueError("evento inesperado")

                async def send_audio():
                    dirty = False
                    async for frame in self._input_ch:
                        async with asyncio.timeout(timeout):
                            if isinstance(frame, self._FlushSentinel):
                                if dirty:
                                    committed.clear()
                                    await ws.send_json({"type": "input_audio_buffer.commit"})
                                    await committed.wait()
                                    dirty = False
                            else:
                                await ws.send_bytes(frame.data.cast("B").tobytes())
                                dirty = True

                tasks = [asyncio.create_task(send_audio()), asyncio.create_task(read_events())]
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    await task
        except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError):
            raise APIConnectionError(ERROR, retryable=False) from None
        finally:
            for task in tasks:
                task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
