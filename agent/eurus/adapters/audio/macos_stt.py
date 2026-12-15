"""Native macOS transcription: a persistent Swift helper (SpeechAnalyzer) fed over stdin."""

import asyncio
import contextlib
import json
import os
import struct
import sys
from array import array
from dataclasses import replace

from livekit import rtc
from livekit.agents import APIConnectionError, stt
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS, NOT_GIVEN

from eurus.adapters.audio.mlx_whisper import vocabulary_terms
from eurus.adapters.observability.logging import logger
from eurus.config.paths import project_path
from eurus.config.settings import macos_stt_options

DOCS = "docs/macos-speech.md"
ERROR = f"macOS STT: el helper dejó de responder; revisa permisos y locale, ver {DOCS}"
FINAL_WAIT = 3.0  # seconds to wait for the final after a turn closes before using the last partial
BOUND_SECONDS = 5  # pending audio cap, as in Nemotron


class MacosSTT(stt.STT):
    def __init__(self, **options):
        super().__init__(
            capabilities=stt.STTCapabilities(
                streaming=True, interim_results=True, offline_recognize=False, manual_flush=True
            )
        )
        self.options = macos_stt_options(options)
        self._process = None
        self._results = None  # lines of the helper's stdout, parsed
        self._readers = []
        self._streams = set()
        self._closed = False
        self._load_lock = asyncio.Lock()

    @property
    def model(self):
        return self.options["model"]

    @property
    def provider(self):
        return "macos-speech-analyzer"

    def _command(self):
        binary = project_path(self.options["binary_path"])
        if not binary.is_file() or not os.access(binary, os.X_OK):
            raise RuntimeError(
                "Falta el helper de STT de macOS: compílalo con "
                f"`sh helpers/macos-stt/build.sh`; ver {DOCS}"
            )
        command = [str(binary), "--stdin", "--locale", self.options["locale"]]
        terms = list(dict.fromkeys([*self.options["vocabulary"], *vocabulary_terms()]))
        if self.options["model"] == "transcriber":
            if terms:
                logger.warning("macOS STT: el modelo transcriber no admite vocabulario; se ignora")
        elif terms:
            command += ["--vocab", "\n".join(terms)]
        return command

    async def load(self):
        async with self._load_lock:
            if self._closed:
                raise RuntimeError("macOS STT está cerrado")
            if self._process is not None and self._process.returncode is None:
                return
            if self._process is not None:
                await self._stop()  # the helper died: reap it before starting another
            if sys.platform != "darwin":
                raise RuntimeError(f"macOS STT requiere macOS 26 o superior; ver {DOCS}")
            command = self._command()
            ready = asyncio.get_running_loop().create_future()
            self._process = await asyncio.create_subprocess_exec(
                *command,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            self._results = asyncio.Queue()
            self._readers = [
                asyncio.create_task(self._read_stderr(ready)),
                asyncio.create_task(self._read_stdout()),
            ]
            try:
                await asyncio.wait_for(ready, self.options["startup_timeout_seconds"])
            except BaseException as exc:
                await self._stop()
                if isinstance(exc, TimeoutError):
                    raise RuntimeError(
                        f"macOS STT: el helper no estuvo listo a tiempo; ver {DOCS}"
                    ) from None
                raise

    async def _read_stderr(self, ready):
        async for raw in self._process.stderr:
            line = raw.decode(errors="replace").strip()
            if line.startswith("Escuchando") and not ready.done():
                ready.set_result(None)
            elif line.startswith("Sin permiso") and not ready.done():
                ready.set_exception(RuntimeError(f"macOS STT: {line}; ver {DOCS}"))
            elif line.startswith("Locale no soportado") and not ready.done():
                ready.set_exception(
                    RuntimeError(f"macOS STT: {line}; prueba otro `locale` o ver {DOCS}")
                )
            else:
                logger.debug("macOS STT helper: {}", line)
        if not ready.done():
            ready.set_exception(
                RuntimeError(f"macOS STT: el helper terminó al arrancar; ver {DOCS}")
            )

    async def _read_stdout(self):
        async for raw in self._process.stdout:
            try:
                message = json.loads(raw)
                self._results.put_nowait((str(message["text"]).strip(), bool(message["final"])))
            except (ValueError, KeyError, TypeError):
                continue
        self._results.put_nowait(None)  # helper gone

    async def _recognize_impl(self, buffer, *, language=NOT_GIVEN, conn_options):
        raise NotImplementedError("macOS STT requiere stream(); no admite reconocimiento batch")

    def stream(self, *, language=NOT_GIVEN, conn_options=DEFAULT_API_CONNECT_OPTIONS):
        if self._closed:
            raise RuntimeError("macOS STT está cerrado")
        stream = MacosStream(
            stt=self,
            language=language if isinstance(language, str) else self.options["locale"],
            conn_options=replace(conn_options, max_retry=0),
        )
        self._streams.add(stream)
        stream._task.add_done_callback(lambda _: self._streams.discard(stream))
        return stream

    async def _stop(self):
        process, self._process = self._process, None
        if process is not None:
            process.stdin.close()  # EOF: the helper exits on its own
            try:
                await asyncio.wait_for(process.wait(), 1)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    process.terminate()
            try:
                await asyncio.wait_for(process.wait(), 5)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    process.kill()
                await process.wait()
        for task in self._readers:
            task.cancel()
        await asyncio.gather(*self._readers, return_exceptions=True)
        self._readers = []

    async def aclose(self):
        self._closed = True
        for stream in list(self._streams):
            await stream.aclose()
        await self._stop()


class MacosStream(stt.RecognizeStream):
    def __init__(self, *, stt, language, conn_options):
        self.language = language
        super().__init__(stt=stt, conn_options=conn_options, sample_rate=16000)

    def flush(self):
        super().flush()
        # A drained resampler must not replay padding on a second flush/end_input.
        self._resampler = None

    def push_frame(self, frame):
        if frame.num_channels not in (1, 2) or not 0 < frame.duration <= 1:
            raise ValueError("macOS STT: usa audio mono/estéreo en bloques de hasta un segundo")
        if self._input_ch._queued_duration + frame.duration > BOUND_SECONDS:
            raise APIConnectionError(
                f"macOS STT: audio pendiente supera {BOUND_SECONDS} segundos", retryable=False
            )
        if frame.num_channels == 2:
            samples = frame.data
            mono = array(
                "h", ((samples[i] + samples[i + 1]) // 2 for i in range(0, len(samples), 2))
            )
            frame = rtc.AudioFrame(mono.tobytes(), frame.sample_rate, 1, len(mono))
        super().push_frame(frame)

    def _event(self, kind, text=""):
        return stt.SpeechEvent(
            type=kind, alternatives=[stt.SpeechData(language=self.language, text=text)]
        )

    async def _run(self):
        # Like a fresh connection per stream (Nemotron, ElevenLabs): a helper that died is
        # started again, and results left over from the previous stream are dropped.
        await self._stt.load()
        process, results = self._stt._process, self._stt._results
        while not results.empty():
            results.get_nowait()
        loop = asyncio.get_running_loop()
        waiting = False  # a turn closed and its final has not arrived
        last_partial = ""
        settled = asyncio.Event()  # the pending final arrived (or was given up on)
        timer = None
        # Audio since the last close: only then is a close sent. Not partials: the helper
        # only emits results while it awaits a finalize, so waiting for one would deadlock.
        pending = False

        def final(text):
            self._event_ch.send_nowait(self._event(stt.SpeechEventType.FINAL_TRANSCRIPT, text))
            self._event_ch.send_nowait(self._event(stt.SpeechEventType.END_OF_SPEECH))

        def settle(text):
            nonlocal waiting, last_partial, timer
            if timer is not None:
                timer.cancel()
            waiting, last_partial, timer = False, "", None
            settled.set()
            if text:
                final(text)

        def give_up():
            # ponytail: no final after the turn closed; the last partial is the best text.
            logger.warning("macOS STT: sin final tras cerrar el turno; uso el parcial")
            settle(last_partial)

        async def write(payload):
            process.stdin.write(struct.pack("<I", len(payload)) + payload)
            await process.stdin.drain()

        async def close_phrase():
            nonlocal waiting, timer, pending
            if not pending:
                return  # nothing new to finalize: the helper would answer nothing
            pending, waiting = False, True
            settled.clear()
            if timer is not None:
                timer.cancel()
            timer = loop.call_later(FINAL_WAIT, give_up)
            await write(b"")

        async def send_audio():
            nonlocal pending
            async for frame in self._input_ch:
                if isinstance(frame, self._FlushSentinel):
                    await close_phrase()
                elif payload := frame.data.cast("B").tobytes():
                    pending = True
                    await write(payload)

        async def read_results():
            nonlocal last_partial
            while (item := await results.get()) is not None:
                text, is_final = item
                if not text:
                    continue
                if is_final:
                    settle(text)
                else:
                    last_partial = text
                    self._event_ch.send_nowait(
                        self._event(stt.SpeechEventType.INTERIM_TRANSCRIPT, text)
                    )
            raise APIConnectionError(ERROR, retryable=False)

        tasks = [
            asyncio.create_task(send_audio()),
            asyncio.create_task(read_results()),
        ]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            if tasks[0] in done and waiting:
                # end_input right after a flush: drain the final before closing.
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(settled.wait(), FINAL_WAIT + 0.5)
            for task in done:
                await task
        except (OSError, ConnectionError):
            raise APIConnectionError(ERROR, retryable=False) from None
        finally:
            if timer is not None:
                timer.cancel()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
