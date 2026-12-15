"""Stable SDK nodes whose voice backends are acquired only on explicit preparation."""

import asyncio
from contextlib import suppress
from dataclasses import replace

from livekit.agents import stt, tts, vad
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS, NOT_GIVEN

from eurus.adapters.livekit.resources import close_components


class VoiceResources:
    def __init__(self, loader, *, tts_streaming=False, stt_streaming=False):
        self.loader = loader
        self.components = None
        self.ready = asyncio.Event()
        self.lock = asyncio.Lock()
        self.closed = False
        self.tts_streaming = tts_streaming
        self.stt_streaming = stt_streaming
        self.stt, self.tts, self.vad = DeferredSTT(self), DeferredTTS(self), DeferredVAD(self)

    async def prepare(self):
        async with self.lock:
            if self.closed:
                raise RuntimeError("voice_resources_closed")
            if self.components is None:
                loading = asyncio.create_task(self.loader())
                try:
                    self.components = await asyncio.shield(loading)
                except asyncio.CancelledError:
                    # Model loaders use threads: finish acquisition before the owner
                    # tears resources down, rather than abandoning a live loader.
                    with suppress(Exception):
                        self.components = await loading
                    raise
                self.ready.set()

    async def aclose(self):
        async with self.lock:
            self.closed = True
            if self.components is not None:
                components, self.components = self.components, None
                await close_components(components)


class DeferredSTT(stt.STT):
    def __init__(self, resources):
        super().__init__(
            capabilities=stt.STTCapabilities(
                streaming=resources.stt_streaming,
                interim_results=resources.stt_streaming,
                manual_flush=resources.stt_streaming,
                offline_recognize=not resources.stt_streaming,
            )
        )
        self.resources = resources

    async def _recognize_impl(self, buffer, *, language=NOT_GIVEN, conn_options):
        if not self.resources.ready.is_set():
            raise RuntimeError("voice_not_prepared")
        return await self.resources.components[0].recognize(
            buffer, language=language, conn_options=conn_options
        )

    def stream(self, *, language=NOT_GIVEN, conn_options=DEFAULT_API_CONNECT_OPTIONS):
        if not self.capabilities.streaming:
            return super().stream(language=language, conn_options=conn_options)
        return DeferredSTTStream(
            stt=self, language=language, conn_options=replace(conn_options, max_retry=0)
        )


class DeferredSTTStream(stt.RecognizeStream):
    def __init__(self, *, stt, language, conn_options):
        self.language = language
        super().__init__(stt=stt, conn_options=conn_options)

    async def _run(self):
        resources = self._stt.resources
        await resources.ready.wait()
        stream = resources.components[0].stream(
            language=self.language, conn_options=self._conn_options
        )

        async def feed():
            async for frame in self._input_ch:
                if isinstance(frame, self._FlushSentinel):
                    stream.flush()
                else:
                    stream.push_frame(frame)
            stream.end_input()

        async def receive():
            async for event in stream:
                self._event_ch.send_nowait(event)

        # Gather must surface feeder failures as well as provider failures.
        tasks = [asyncio.create_task(feed()), asyncio.create_task(receive())]
        try:
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await stream.aclose()


class DeferredTTS(tts.TTS):
    def __init__(self, resources):
        # All supported providers are configured for 24 kHz mono in the loader.
        super().__init__(
            capabilities=tts.TTSCapabilities(streaming=resources.tts_streaming),
            sample_rate=24000,
            num_channels=1,
        )
        self.resources = resources

    def synthesize(self, text, *, conn_options=DEFAULT_API_CONNECT_OPTIONS):
        if not self.resources.ready.is_set():
            raise RuntimeError("voice_not_prepared")
        return self.resources.components[1].synthesize(text, conn_options=conn_options)

    def stream(self, *, conn_options=DEFAULT_API_CONNECT_OPTIONS):
        if not self.resources.ready.is_set():
            raise RuntimeError("voice_not_prepared")
        return self.resources.components[1].stream(conn_options=conn_options)


class DeferredVAD(vad.VAD):
    def __init__(self, resources):
        super().__init__(capabilities=vad.VADCapabilities(update_interval=0.032))
        self.resources = resources

    def stream(self):
        return DeferredVADStream(self)


class DeferredVADStream(vad.VADStream):
    async def _main_task(self):
        resources = self._vad.resources
        await resources.ready.wait()
        stream = resources.components[2].stream()

        async def feed():
            async for frame in self._input_ch:
                if isinstance(frame, self._FlushSentinel):
                    stream.flush()
                else:
                    stream.push_frame(frame)
            stream.end_input()

        task = asyncio.create_task(feed())
        try:
            async for event in stream:
                self._event_ch.send_nowait(event)
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            await stream.aclose()
