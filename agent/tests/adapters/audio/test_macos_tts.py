import asyncio
import sys
from array import array
from types import SimpleNamespace

import pytest

from eurus.adapters.audio import macos_tts
from eurus.adapters.audio.macos_tts import MacosTTS, pick_voice, to_pcm16


def voice(name, quality, language="es-MX", identifier=None):
    return SimpleNamespace(
        name=lambda: name,
        quality=lambda: quality,
        language=lambda: language,
        identifier=lambda: identifier or f"com.apple.voice.{name}",
    )


class Floats:
    def __init__(self, samples):
        self.samples = samples

    def as_buffer(self, count):
        return array("f", self.samples[:count]).tobytes()


def buffer(samples, rate=22050):
    return SimpleNamespace(
        frameLength=lambda: len(samples),
        format=lambda: SimpleNamespace(sampleRate=lambda: rate),
        floatChannelData=lambda: [Floats(samples)],
    )


class FakeAV:
    """AVFoundation + Foundation stand-in: one buffer is delivered per run loop pump."""

    AVSpeechBoundaryImmediate = 0

    def __init__(self, voices, utterances):
        self.voices, self.utterances = voices, utterances  # text → list of float lists
        self.pending = []  # (callback, remaining buffers)
        self.stopped = 0
        self.delivered = 0
        outer = self

        class Voice:
            @staticmethod
            def speechVoices():
                return outer.voices

        class Utterance:
            @staticmethod
            def speechUtteranceWithString_(text):
                u = SimpleNamespace(text=text)
                u.setVoice_ = lambda v: setattr(u, "voice", v)
                u.setRate_ = lambda r: setattr(u, "rate", r)
                u.setPitchMultiplier_ = lambda p: setattr(u, "pitch", p)
                return u

        class Synth:
            @staticmethod
            def alloc():
                return SimpleNamespace(init=lambda: outer.synth)

        self.AVSpeechSynthesisVoice, self.AVSpeechUtterance = Voice, Utterance
        self.AVSpeechSynthesizer = Synth
        self.synth = SimpleNamespace(
            writeUtterance_toBufferCallback_=self.write, stopSpeakingAtBoundary_=self.stop
        )
        loop = SimpleNamespace(runUntilDate_=lambda date: self.pump())
        self.NSRunLoop = SimpleNamespace(currentRunLoop=lambda: loop)
        self.NSDate = SimpleNamespace(dateWithTimeIntervalSinceNow_=lambda s: s)

    def write(self, utterance, callback):
        self.last = utterance
        chunks = [buffer(c) for c in self.utterances.get(utterance.text, [[0.1]])]
        self.pending.append([callback, [*chunks, buffer([])]])

    def stop(self, boundary):
        self.stopped += 1
        self.pending.clear()

    def pump(self):
        for item in self.pending:
            if item[1]:
                self.delivered += 1
                item[0](item[1].pop(0))


@pytest.fixture
def av(monkeypatch):
    fake = FakeAV(
        [voice("Paulina", 1), voice("Paulina (Enhanced)", 2), voice("Mónica", 3)],
        {
            "Hola.": [[0.5]],
            "uno": [[0.5, -0.5], [0.25], [0.1], [0.2]],
            "dos": [[0.3, 0.3]],
        },
    )
    monkeypatch.setitem(sys.modules, "AVFoundation", fake)
    monkeypatch.setitem(sys.modules, "Foundation", fake)
    return fake


def test_picks_enhanced_over_compact_and_falls_back_by_language():
    voices = [voice("Paulina", 1), voice("Paulina (Enhanced)", 2), voice("Mónica", 3)]
    chosen, fallback = pick_voice(voices, "Paulina", "es")
    assert chosen.name() == "Paulina (Enhanced)" and not fallback
    chosen, fallback = pick_voice(voices, "Nadie", "es")
    assert chosen.name() == "Mónica" and fallback


def test_fallback_skips_eloquence_and_errors_without_voices():
    voices = [voice("Grandpa", 3, identifier="com.apple.eloquence.es-MX.Grandpa")]
    with pytest.raises(RuntimeError, match="Contenido leído"):
        pick_voice(voices, "Paulina", "es")
    with pytest.raises(RuntimeError, match="Contenido leído"):
        pick_voice([voice("Alex", 2, "en-US")], "Paulina", "es")


def test_float32_becomes_pcm16():
    assert array("h", to_pcm16([0.0, 1.0, -1.0, 2.0, 0.5])).tolist() == [
        0,
        32767,
        -32767,
        32767,
        16383,
    ]


@pytest.mark.asyncio
async def test_load_warns_on_language_fallback_and_learns_sample_rate(av, monkeypatch):
    warnings = []
    monkeypatch.setattr(macos_tts.logger, "warning", lambda *a: warnings.append(a))
    speech = MacosTTS(voice="Nadie")
    await speech.load()
    assert warnings and speech._voice.name() == "Mónica"
    assert speech.sample_rate == 22050
    await speech.aclose()


@pytest.mark.asyncio
async def test_load_without_voices_fails_before_microphone(av):
    av.voices = []
    with pytest.raises(RuntimeError, match="Contenido leído"):
        await MacosTTS().load()


@pytest.mark.asyncio
async def test_load_without_pyobjc_is_actionable(monkeypatch):
    monkeypatch.setitem(sys.modules, "AVFoundation", None)
    speech = MacosTTS()  # importing the module and building the provider needs no PyObjC
    with pytest.raises(RuntimeError, match="PyObjC"):
        await speech.load()


@pytest.mark.asyncio
async def test_rate_pitch_and_voice_reach_the_utterance(av):
    speech = MacosTTS(rate=0.4, pitch=1.2)
    await speech.load()
    [pcm async for pcm in speech._audio("dos")]
    assert (av.last.rate, av.last.pitch, av.last.voice.name()) == (0.4, 1.2, "Paulina (Enhanced)")
    await speech.aclose()


@pytest.mark.asyncio
async def test_first_chunk_is_published_before_the_utterance_ends(av):
    speech = MacosTTS()
    await speech.load()
    av.delivered = 0
    audio = speech.read_audio("uno")
    first = await asyncio.wait_for(anext(audio), 2)
    assert array("h", first).tolist() == [16383, -16383]
    assert av.delivered < 5  # 4 buffers + the closing one still pending
    rest = [pcm async for pcm in audio]
    assert len(rest) == 3
    await speech.aclose()


@pytest.mark.asyncio
async def test_cancel_stops_synthesis_and_does_not_leak_into_the_next_stream(av):
    speech = MacosTTS()
    await speech.load()
    audio = speech._audio("uno")
    await asyncio.wait_for(anext(audio), 2)
    await audio.aclose()
    assert av.stopped == 1
    chunks = [pcm async for pcm in speech._audio("dos")]
    assert [array("h", c).tolist() for c in chunks] == [[9830, 9830]]
    await speech.aclose()


@pytest.mark.asyncio
async def test_stream_cuts_segments_and_declares_voice_rate(av):
    speech = MacosTTS(segment_chars=16, segment_timeout_ms=10)
    await speech.load()
    chunked = speech.synthesize("dos")
    frames = [event.frame async for event in chunked]
    assert frames and all(f.sample_rate == 22050 for f in frames)
    await speech.aclose()
