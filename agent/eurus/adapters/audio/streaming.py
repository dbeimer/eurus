"""Bounded LiveKit text/audio streams shared by the local incremental TTS adapters."""

import asyncio
import contextlib
import re
import uuid

from livekit.agents import tts

PCM_CHUNK = 3840  # 80 ms at mono PCM16/24 kHz.
BUFFER_CHUNKS = 4
MAX_PENDING_CHARS = 4096


def segment_cut(text: str, limit: int) -> int:
    punctuation = re.search(r"[.!?…;:\n]\s", text[:limit])
    # A lone word is not cut at a stop (prosody), except after an ellipsis: "Bueno… veamos."
    if punctuation and (punctuation[0][0] == "…" or len(text[: punctuation.end()].split()) > 1):
        return punctuation.end()
    if len(text) >= limit:
        return text.rfind(" ", 0, limit) + 1 or limit
    return 0


class _BoundedAudio:
    """Count downstream consumption: the SDK's metrics tee otherwise drains without bounds."""

    def _init_buffer(self):
        self._published = 0
        self._consumed = 0
        self._consumption = asyncio.Event()
        self._closing = False
        self._tts._streams.add(self)

    async def _publish(self, emitter, pcm):
        while self._published - self._consumed + len(pcm) > PCM_CHUNK * BUFFER_CHUNKS:
            self._consumption.clear()
            await self._consumption.wait()
        emitter.push(pcm)
        self._published += len(pcm)

    async def __anext__(self):
        if error := getattr(self, "_input_error", None):
            raise error
        if self._closing:
            raise StopAsyncIteration
        try:
            event = await super().__anext__()
        except StopAsyncIteration:
            self._tts._streams.discard(self)
            if error := getattr(self, "_input_error", None):
                raise error
            raise
        if error := getattr(self, "_input_error", None):
            raise error
        if self._closing:
            raise StopAsyncIteration
        self._consumed = min(self._published, self._consumed + len(event.frame.data) * 2)
        self._consumption.set()
        return event

    async def aclose(self):
        self._closing = True
        try:
            await super().aclose()
        finally:
            self._tts._streams.discard(self)


class LocalChunkedStream(_BoundedAudio, tts.ChunkedStream):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._init_buffer()

    async def _run(self, output_emitter):
        output_emitter.initialize(
            request_id=uuid.uuid4().hex,
            sample_rate=self._tts.sample_rate,
            num_channels=1,
            mime_type="audio/pcm",
            frame_size_ms=20,
        )
        text = self.input_text
        while text.strip():
            cut = segment_cut(text, self._tts.options["segment_chars"]) or len(text)
            segment, text = text[:cut], text[cut:]
            if not segment.strip():
                continue
            async with contextlib.aclosing(
                self._tts._audio(segment, self._conn_options.timeout)
            ) as audio:
                async for pcm in audio:
                    await self._publish(output_emitter, pcm)
        output_emitter.flush()


class LocalSynthesizeStream(_BoundedAudio, tts.SynthesizeStream):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._init_buffer()
        self._pending_chars = 0
        self._last_flush = False
        self._input_error = None

    def push_text(self, token):
        if self._input_ch.closed or not token:
            return
        if self._pending_chars + len(token) > MAX_PENDING_CHARS:
            self._input_error = BufferError(
                f"{self._tts.label}: texto pendiente excede 4096 caracteres"
            )
            self._input_ch.close()
            self._task.cancel()
            raise self._input_error
        super().push_text(token)
        self._input_buffer.clear()  # No retries/replay after partial local audio.
        self._pending_chars += len(token)
        self._last_flush = False

    def flush(self):
        # Keep one logical SDK segment; subsequent text after SDK flush would be dropped in 1.8.
        if not self._input_ch.closed and not self._last_flush:
            self._input_ch.send_nowait(self._FlushSentinel())
            self._last_flush = True

    def end_input(self):
        if self._input_ch.closed:
            return
        if self._mtc_text:
            self._mtc_pending_texts.append(self._mtc_text)
            self._mtc_text = ""
        self.flush()
        self._input_ch.close()
        self._input_ended = True

    async def _segments(self):
        pending = ""
        deadline = None
        loop = asyncio.get_running_loop()
        timeout = self._tts.options["segment_timeout_ms"] / 1000
        while True:
            wait = max(0, deadline - loop.time()) if deadline is not None else None
            try:
                event = await asyncio.wait_for(self._input_ch.__anext__(), timeout=wait)
            except TimeoutError:
                yield pending
                pending, deadline = "", None
                continue
            except StopAsyncIteration:
                if pending:
                    yield pending
                return
            if isinstance(event, self._FlushSentinel):
                if pending:
                    yield pending
                pending, deadline = "", None
                continue
            pending += event
            while cut := segment_cut(pending, self._tts.options["segment_chars"]):
                yield pending[:cut]
                pending = pending[cut:]
                deadline = None
            if pending and deadline is None:
                deadline = loop.time() + timeout

    async def _run(self, output_emitter):
        identifier = uuid.uuid4().hex
        output_emitter.initialize(
            request_id=identifier,
            sample_rate=self._tts.sample_rate,
            num_channels=1,
            mime_type="audio/pcm",
            frame_size_ms=20,
            stream=True,
        )
        started = False
        async for segment in self._segments():
            if segment.strip():
                if not started:
                    output_emitter.start_segment(segment_id=identifier)
                    started = True
                self._mark_started()
                async with contextlib.aclosing(
                    self._tts._audio(segment, self._conn_options.timeout)
                ) as audio:
                    async for pcm in audio:
                        await self._publish(output_emitter, pcm)
                output_emitter.flush()
            self._pending_chars -= len(segment)
        if started:
            output_emitter.end_segment()
