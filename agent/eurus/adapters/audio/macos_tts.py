"""Native macOS speech (AVSpeechSynthesizer) rendered to PCM buffers through PyObjC."""

import asyncio
import contextlib
import sys
from array import array
from dataclasses import replace

from livekit.agents import tts
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS

from eurus.adapters.audio.streaming import LocalChunkedStream, LocalSynthesizeStream
from eurus.adapters.observability.logging import logger
from eurus.config.settings import macos_tts_options

DOCS = "docs/macos-speech.md"
NO_VOICES = (
    "macOS TTS: no hay voces instaladas para el idioma configurado; descárgalas en "
    f"Ajustes > Accesibilidad > Contenido leído; ver {DOCS}"
)
QUALITY = {1: "compacta", 2: "mejorada", 3: "premium"}
PUMP_SECONDS = 0.005


def pick_voice(voices, voice, language):
    """Highest quality voice whose name starts with `voice`; else the best of `language`."""
    chosen = [v for v in voices if str(v.name()).startswith(voice)]
    fallback = not chosen
    if fallback:
        chosen = [
            v
            for v in voices
            if str(v.language()).startswith(language) and ".eloquence." not in str(v.identifier())
        ]
    if not chosen:
        raise RuntimeError(NO_VOICES)
    return max(chosen, key=lambda v: (v.quality(), str(v.name()).startswith(voice))), fallback


def to_pcm16(samples) -> bytes:
    """float32 samples in [-1, 1] → little-endian PCM16."""
    pcm = array("h", (max(-32768, min(32767, int(x * 32767))) for x in samples))
    if sys.byteorder == "big":
        pcm.byteswap()
    return pcm.tobytes()


class MacosTTS(tts.TTS):
    label = "macOS TTS"

    def __init__(self, **options):
        super().__init__(
            capabilities=tts.TTSCapabilities(streaming=True), sample_rate=22050, num_channels=1
        )
        self.options = macos_tts_options(options)
        self._synth = None
        self._av = None
        self._foundation = None
        self._voice = None
        self._rate_known = False
        self._closed = False
        self._load_lock = asyncio.Lock()
        self._generation_lock = asyncio.Lock()
        self._streams = set()

    @property
    def model(self):
        return "AVSpeechSynthesizer"

    @property
    def provider(self):
        return "macos-avspeech"

    async def load(self):
        async with self._load_lock:
            if self._closed:
                raise RuntimeError("macOS TTS está cerrado")
            if self._synth is not None:
                return
            if sys.platform != "darwin":
                raise RuntimeError(f"macOS TTS requiere macOS; ver {DOCS}")
            try:
                import AVFoundation
                import Foundation
            except ImportError:
                raise RuntimeError(
                    f"macOS TTS: falta PyObjC (pyobjc-framework-AVFoundation); ver {DOCS}"
                ) from None
            self._av, self._foundation = AVFoundation, Foundation
            voice, fallback = pick_voice(
                AVFoundation.AVSpeechSynthesisVoice.speechVoices(),
                self.options["voice"],
                self.options["language"],
            )
            if fallback:
                logger.warning(
                    "macOS TTS: la voz {} no está instalada; uso {}",
                    self.options["voice"],
                    voice.name(),
                )
            logger.info(
                "macOS TTS: voz {} ({}, calidad {})",
                voice.name(),
                voice.language(),
                QUALITY.get(int(voice.quality()), voice.quality()),
            )
            self._voice = voice
            self._synth = AVFoundation.AVSpeechSynthesizer.alloc().init()
            try:
                # Warm-up: also learns the voice's real sample rate (22 050 Hz for Paulina).
                if not [pcm async for pcm in self._audio("Hola.")]:
                    raise RuntimeError("sin audio")
            except Exception:
                self._synth = None
                raise RuntimeError(f"macOS TTS: la voz no produjo audio; ver {DOCS}") from None

    async def _pump(self):
        # ponytail: AVSpeech delivers buffer callbacks only through the *main thread's* run
        # loop (a dedicated thread's loop never fires them), so the asyncio loop pumps it while an
        # utterance is active. Requires the event loop in the main thread; no thread-based variant.
        run_loop, date = self._foundation.NSRunLoop.currentRunLoop(), self._foundation.NSDate
        while True:
            run_loop.runUntilDate_(date.dateWithTimeIntervalSinceNow_(0))
            await asyncio.sleep(PUMP_SECONDS)

    async def _audio(self, text, timeout=30):
        async with self._generation_lock:
            if self._closed or self._synth is None:
                raise RuntimeError("macOS TTS no está preparado; vuelve a preparar voz")
            loop = asyncio.get_running_loop()
            queue: asyncio.Queue = asyncio.Queue()
            active = True

            def deliver(buffer):
                # The callback may run on any thread; samples are copied before leaving it.
                if not active:
                    return
                count = int(buffer.frameLength())
                if count == 0:
                    loop.call_soon_threadsafe(queue.put_nowait, None)
                    return
                if not self._rate_known:
                    self._rate_known = True
                    self._sample_rate = int(buffer.format().sampleRate())
                samples = array("f")
                samples.frombytes(bytes(buffer.floatChannelData()[0].as_buffer(count)))
                loop.call_soon_threadsafe(queue.put_nowait, to_pcm16(samples))

            utterance = self._av.AVSpeechUtterance.speechUtteranceWithString_(text)
            utterance.setVoice_(self._voice)
            utterance.setRate_(self.options["rate"])
            utterance.setPitchMultiplier_(self.options["pitch"])
            finished = False
            pump = asyncio.create_task(self._pump())
            try:
                self._synth.writeUtterance_toBufferCallback_(utterance, deliver)
                while True:
                    try:
                        pcm = await asyncio.wait_for(queue.get(), timeout)
                    except TimeoutError:
                        raise RuntimeError("macOS TTS: tiempo de espera de audio agotado") from None
                    if pcm is None:
                        finished = True
                        return
                    yield pcm
            finally:
                active = False
                pump.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await pump
                if not finished:  # cancelled or failed: drop the rest of the utterance
                    self._synth.stopSpeakingAtBoundary_(self._av.AVSpeechBoundaryImmediate)

    def read_audio(self, text):
        """PCM16 mono chunks of one segment at `sample_rate`, for the reading tool: same
        synthesizer and generation lock as Eurus's voice."""
        return self._audio(text)

    def stream(self, *, conn_options=DEFAULT_API_CONNECT_OPTIONS):
        if self._closed:
            raise RuntimeError("macOS TTS está cerrado")
        return LocalSynthesizeStream(tts=self, conn_options=replace(conn_options, max_retry=0))

    def synthesize(self, text, *, conn_options=DEFAULT_API_CONNECT_OPTIONS):
        if self._closed:
            raise RuntimeError("macOS TTS está cerrado")
        return LocalChunkedStream(
            tts=self, input_text=text, conn_options=replace(conn_options, max_retry=0)
        )

    async def aclose(self):
        self._closed = True
        for stream in list(self._streams):
            await stream.aclose()
        async with self._load_lock:
            self._synth = None
