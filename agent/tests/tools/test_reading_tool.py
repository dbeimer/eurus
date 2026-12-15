import asyncio
import contextlib
import time
from types import SimpleNamespace

import pytest

from eurus.tools.reading_tool import Reader, ReadingError, Source, load_text, sentences

OPTS = {"max_file_mb": 5, "lead_seconds": 1000, "resume_delay_seconds": 0.05, "auto_resume": True}
CHUNK = b"\x01\x00" * 1920  # 80 ms at 24 kHz
SECRET = "zafiro"  # a word only the document contains


# ── load_text ──────────────────────────────────────────────────────────────────────────────


def test_load_text_accepts_utf8_text(tmp_path):
    file = tmp_path / "libro.md"
    file.write_text("Érase una vez. Fin.", encoding="utf-8")
    assert load_text(str(file), OPTS, [str(tmp_path)]) == ("libro.md", "Érase una vez. Fin.")


def test_load_text_rejects_binary_outside_oversized_and_empty(tmp_path):
    binary = tmp_path / "a.bin"
    binary.write_bytes(bytes(range(256)) * 20)
    with pytest.raises(ReadingError, match="not a text file"):
        load_text(str(binary), OPTS, [str(tmp_path)])
    outside = tmp_path.parent / "fuera.txt"
    outside.write_text("hola")
    try:
        with pytest.raises(ReadingError, match="outside"):
            load_text(str(outside), OPTS, [str(tmp_path)])
    finally:
        outside.unlink()
    with pytest.raises(ReadingError, match="not a file"):
        load_text(str(tmp_path), OPTS, [str(tmp_path)])
    big = tmp_path / "big.txt"
    big.write_text("a" * 2048)
    with pytest.raises(ReadingError, match="larger than"):
        load_text(str(big), OPTS | {"max_file_mb": 0.001}, [str(tmp_path)])
    empty = tmp_path / "vacio.txt"
    empty.write_text(" \n")
    with pytest.raises(ReadingError, match="empty"):
        load_text(str(empty), OPTS, [str(tmp_path)])


# ── sentences ──────────────────────────────────────────────────────────────────────────────

TEXT = (
    "El Sr. López pagó 3.5 euros. ¿Volverá mañana? ¡Claro que sí!\n\n"
    "Segundo párrafo sin punto final\n\nTercero; con punto y coma… y fin."
)


def test_sentences_cut_at_strong_punctuation_and_paragraphs():
    pieces = [s for _, s in sentences(TEXT)]
    assert [p.strip() for p in pieces] == [
        "El Sr. López pagó 3.5 euros.",
        "¿Volverá mañana?",
        "¡Claro que sí!",
        "Segundo párrafo sin punto final",
        "Tercero;",
        "con punto y coma…",
        "y fin.",
    ]
    assert "".join(pieces) == TEXT
    assert list(sentences("")) == []


def test_sentences_from_an_intermediate_start_match_the_full_run():
    full = list(sentences(TEXT))
    for index, (offset, _) in enumerate(full):
        assert list(sentences(TEXT, offset)) == full[index:]
    assert list(sentences(TEXT)) == full  # deterministic


def test_long_sentence_is_cut_at_comma_or_space_never_inside_a_word():
    words = "palabra " * 40
    text = f"Una frase larga, con comas, {words}y sin puntos hasta el final."
    pieces = [s for _, s in sentences(text, limit=40)]
    assert "".join(pieces) == text
    assert all(len(p.rstrip()) <= 40 for p in pieces)
    assert all(p.endswith((" ", ".")) for p in pieces)  # every cut falls after a space
    assert pieces[0] == "Una frase larga, con comas, "


# ── Reader with a fake session and synthesizer ─────────────────────────────────────────────


class FakeTTS:
    options = {"segment_chars": 120}

    def __init__(self):
        self.spoken, self.open = [], 0

    async def read_audio(self, text):
        self.spoken.append(text)
        self.open += 1
        try:
            yield CHUNK
        finally:
            self.open -= 1


class Handle:
    def __init__(self):
        self.interrupted, self.finished, self.task = False, asyncio.Event(), None

    def done(self):
        return self.finished.is_set()

    def interrupt(self):
        self.interrupted = True
        self.task.cancel()

    async def wait_for_playout(self):
        await self.finished.wait()


class Output:
    audio = object()

    def __init__(self):
        self.audio_enabled, self.toggles = True, []

    def set_audio_enabled(self, enabled):
        self.audio_enabled = enabled
        self.toggles.append(enabled)


class FakeSession:
    def __init__(self, tts):
        self.tts = tts
        self.output = Output()
        self.user_state = self.agent_state = "listening"
        self.current_speech = None
        self.says, self.handles, self.replies, self.frames = [], [], [], []

    def say(self, text, *, audio, add_to_chat_ctx):
        self.says.append((text, add_to_chat_ctx))
        handle = Handle()

        async def consume():
            try:
                async with contextlib.aclosing(audio):
                    async for frame in audio:
                        self.frames.append((frame.duration, time.monotonic()))
            except asyncio.CancelledError:
                pass
            finally:
                handle.finished.set()

        handle.task = asyncio.create_task(consume())
        self.handles.append(handle)
        return handle

    def generate_reply(self, *, instructions):
        self.replies.append(instructions)


def _book(count=400):
    return "".join(f"Frase número {n} con el {SECRET}. " for n in range(count))


def _reader(**opts):
    tts = FakeTTS()
    session = FakeSession(tts)
    return Reader(session, OPTS | opts), session, tts


async def _until(condition, timeout=3):
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.01)


@pytest.mark.asyncio
async def test_long_text_is_read_whole_in_order_outside_the_conversation():
    reader, session, tts = _reader()
    text = _book(700)
    assert len(text) > 20000
    status = await reader.start(Source("libro.md", text))
    assert SECRET not in status and "libro.md" in status
    await _until(lambda: reader.state == "done")
    assert "".join(tts.spoken).replace(" ", "") == text.replace(" ", "")
    assert session.says == [("", False)]  # no text: no transcription, no chat history
    assert len(session.replies) == 1  # the end notice is generated by the model
    assert "libro.md" in session.replies[0] and SECRET not in session.replies[0]
    assert reader.status() == "done: no reading"
    assert await reader.continue_() == "done: no reading"


@pytest.mark.asyncio
async def test_audio_never_runs_further_ahead_than_the_lead():
    reader, session, _ = _reader(lead_seconds=0.05)
    await reader.start(Source("a.txt", "Uno. Dos. Tres. Cuatro. Cinco. Seis."))
    await _until(lambda: reader.state == "done")
    first = session.frames[0][1]
    sent = 0.0
    for duration, at in session.frames:
        # What was delivered before this frame may lead the clock by the margin at most.
        assert sent - (at - first) <= 0.05 + 0.03
        sent += duration


@pytest.mark.asyncio
async def test_interruption_resumes_by_itself_at_the_sentence_that_was_sounding():
    reader, session, tts = _reader(lead_seconds=0.01)
    await reader.start(Source("a.txt", _book(12)))
    await _until(lambda: len(session.frames) >= 4)
    # Synthesis runs ahead of playback: what sounded is what reached the session, not what
    # the synthesizer was asked for.
    sounding, asked = len(session.frames) - 1, len(tts.spoken)
    session.agent_state = "speaking"  # Eurus answers the user's turn
    session.handles[0].interrupt()
    await _until(lambda: reader.state == "interrupted")
    assert reader.status().startswith("interrupted:") and SECRET not in reader.status()
    await asyncio.sleep(0.2)
    assert len(session.says) == 1  # not while a reply is playing or queued
    session.agent_state, session.current_speech = "listening", object()
    await asyncio.sleep(0.2)
    assert len(session.says) == 1
    session.current_speech = None
    await _until(lambda: len(session.says) == 2)
    await _until(lambda: reader.state == "done")
    resumed = tts.spoken[asked]
    index = int(resumed.split()[2])
    assert sounding - 2 <= index <= sounding  # the interrupted sentence or just before it
    numbers = [int(s.split()[2]) for s in tts.spoken[asked:]]
    assert numbers == list(range(index, 12))  # nothing skipped after resuming
    assert session.says == [("", False)] * 2


@pytest.mark.asyncio
async def test_pause_during_the_turn_holds_until_continue():
    reader, session, tts = _reader(lead_seconds=0.01)
    await reader.start(Source("a.txt", _book(12)))
    await _until(lambda: len(tts.spoken) >= 3)
    session.handles[0].interrupt()
    await _until(lambda: reader.state == "interrupted")
    assert (await reader.pause()).startswith("paused:")
    await asyncio.sleep(0.2)
    assert len(session.says) == 1 and reader.status().startswith('paused: "a.txt"')
    assert (await reader.continue_()).startswith("reading:")
    await _until(lambda: reader.state == "done")
    assert len(session.says) == 2


@pytest.mark.asyncio
async def test_without_auto_resume_an_interruption_stays_paused():
    reader, session, tts = _reader(lead_seconds=0.01, auto_resume=False)
    await reader.start(Source("a.txt", _book(12)))
    await _until(lambda: len(tts.spoken) >= 3)
    session.handles[0].interrupt()
    await _until(lambda: reader.state == "paused")
    assert reader.status().startswith("paused")  # what `reading status` tells the model
    await asyncio.sleep(0.2)
    assert len(session.says) == 1
    await reader.continue_()
    await _until(lambda: reader.state == "done")


@pytest.mark.asyncio
async def test_stop_cancels_the_task_and_closes_the_generator():
    reader, session, tts = _reader(lead_seconds=0.01)
    await reader.start(Source("a.txt", _book(12)))
    await _until(lambda: len(tts.spoken) >= 2)
    assert await reader.stop() == "idle: no reading"
    assert tts.open == 0 and session.handles[0].interrupted
    await asyncio.sleep(0.1)
    assert len(session.says) == 1 and not session.replies


@pytest.mark.asyncio
async def test_start_during_a_pause_replaces_the_reading():
    reader, session, tts = _reader(lead_seconds=0.01)
    await reader.start(Source("a.txt", _book(12)))
    await _until(lambda: len(tts.spoken) >= 3)
    await reader.pause()
    spoken = len(tts.spoken)
    await reader.start(Source("b.txt", "Otro texto. Con dos frases."))
    await _until(lambda: reader.state == "done")
    assert tts.spoken[spoken:] == ["Otro texto.", "Con dos frases."]
    assert "b.txt" in session.replies[0]


@pytest.mark.asyncio
async def test_failing_follow_does_not_stop_the_reading():
    reader, session, tts = _reader()
    source = Source("a.txt", "Uno. Dos. Tres.")
    seen = []

    async def follow(offset, sentence):
        seen.append((offset, sentence))
        raise RuntimeError("viewer closed")

    source.follow = follow
    await reader.start(source)
    await _until(lambda: reader.state == "done")
    assert tts.spoken == ["Uno.", "Dos.", "Tres."]
    assert seen == [(0, "Uno. "), (5, "Dos. "), (10, "Tres.")]


@pytest.mark.asyncio
async def test_start_requires_a_local_voice():
    reader, session, _ = _reader()
    session.tts = object()  # a cloud synthesizer has no read_audio
    with pytest.raises(ReadingError, match="voice"):
        await reader.start(Source("a.txt", "Uno."))
    assert reader.state == "idle"


@pytest.mark.asyncio
async def test_text_mode_loads_the_deferred_voice_and_keeps_replies_silent():
    reader, session, tts = _reader()
    loads = []

    class Resources:  # VoiceResources before the voice was ever prepared
        components = None

        async def prepare(self):
            loads.append(1)
            self.components = (None, tts, None)

    session.tts = SimpleNamespace(resources=Resources())
    session.output.audio_enabled = False  # text mode
    await reader.start(Source("a.txt", "Uno. Dos."))
    await _until(lambda: reader.state == "done")
    assert loads == [1] and tts.spoken == ["Uno.", "Dos."]
    # On only while the speech task starts; off again for Eurus's text replies.
    assert session.output.toggles == [True, False] and not session.output.audio_enabled


@pytest.mark.asyncio
async def test_losing_the_audio_device_pauses_instead_of_passing_for_the_end():
    reader, session, tts = _reader(lead_seconds=0.01)
    device = [True]
    reader.can_play = lambda: device[0]
    await reader.start(Source("a.txt", _book(12)))
    await _until(lambda: len(tts.spoken) >= 3)
    device[0] = False  # the console switched to text mode: no device, and it interrupts
    session.handles[0].interrupt()
    await _until(lambda: reader.state == "paused")
    await asyncio.sleep(0.2)
    assert len(session.says) == 1 and not session.replies
    with pytest.raises(ReadingError, match="no audio output"):
        await reader.continue_()
    device[0] = True
    await reader.continue_()
    await _until(lambda: reader.state == "done")


@pytest.mark.asyncio
@pytest.mark.parametrize("audio_enabled", [True, False])
async def test_real_session_gets_audio_but_no_transcript_and_no_history(audio_enabled):
    """The claim the tool rests on, against the real SDK: `say("", audio=...)` plays the
    audio and leaves the chat context and the transcription untouched."""
    from livekit.agents import Agent, AgentSession
    from livekit.agents.voice import io

    class AudioSink(io.AudioOutput):
        def __init__(self):
            capabilities = io.AudioOutputCapabilities(pause=False)
            super().__init__(label="sink", capabilities=capabilities, sample_rate=24000)
            self.duration = 0.0

        async def capture_frame(self, frame):
            await super().capture_frame(frame)
            self.duration += frame.duration

        def flush(self):
            super().flush()
            self.on_playback_finished(playback_position=self.duration, interrupted=False)

        def clear_buffer(self):
            pass

    class TextSink(io.TextOutput):
        def __init__(self):
            super().__init__(label="text", next_in_chain=None)
            self.text = ""

        async def capture_text(self, text):
            self.text += text

        def flush(self):
            pass

    session = AgentSession()
    audio, text = AudioSink(), TextSink()
    session.output.audio, session.output.transcription = audio, text
    session.output.set_audio_enabled(audio_enabled)  # False: Eurus in text mode
    await session.start(Agent(instructions=""))
    tts = FakeTTS()
    reader = Reader(session, OPTS)
    reader._tts = lambda: tts
    told = []
    reader._tell = told.append
    try:
        await reader.start(Source("a.txt", f"Uno con {SECRET}. Dos. Tres."))
        await _until(lambda: reader.state == "done")
        assert audio.duration == pytest.approx(0.24)
        assert text.text == "" and told
        assert session.output.audio_enabled is audio_enabled
        assert not [item for item in session.history.items if item.type == "message"]
    finally:
        await reader.stop()
        await session.aclose()


@pytest.mark.asyncio
async def test_synthesis_runs_ahead_across_sentence_boundaries():
    # With a long lead the next sentence is requested while the previous one is still being
    # paced out: the voice never waits for a full stop to start synthesizing.
    reader, session, tts = _reader(lead_seconds=0.01)
    paced = asyncio.Event()
    original = session.say

    def slow_say(text, *, audio, add_to_chat_ctx):
        async def gated():
            async with contextlib.aclosing(audio):
                async for frame in audio:
                    yield frame
                    paced.set()
                    await asyncio.sleep(0.2)  # playback is slow; synthesis must not wait

        return original(text, audio=gated(), add_to_chat_ctx=add_to_chat_ctx)

    session.say = slow_say
    await reader.start(Source("a.txt", "Uno. Dos. Tres. Cuatro."))
    await paced.wait()
    await _until(lambda: len(tts.spoken) >= 3, timeout=0.3)
    await reader.stop()


@pytest.mark.asyncio
async def test_headings_and_stopless_paragraphs_get_a_full_stop():
    reader, _, tts = _reader()
    await reader.start(Source("a.txt", "Capítulo uno\n\nTexto del capítulo.\n\nFin sin punto\n"))
    await _until(lambda: reader.state == "done")
    assert tts.spoken == ["Capítulo uno.", "Texto del capítulo.", "Fin sin punto."]


@pytest.mark.asyncio
async def test_reader_with_macos_tts_reads_per_segment_at_22050_hz(monkeypatch):
    import sys

    from eurus.adapters.audio.macos_tts import MacosTTS
    from tests.adapters.audio.test_macos_tts import FakeAV, voice

    fake = FakeAV(
        [voice("Paulina (Enhanced)", 2)],
        {"Hola.": [[0.5]], "Uno.": [[0.1] * 220], "Dos.": [[0.1] * 220]},
    )
    monkeypatch.setitem(sys.modules, "AVFoundation", fake)
    monkeypatch.setitem(sys.modules, "Foundation", fake)
    tts = MacosTTS()
    await tts.load()
    spoken = []
    read = tts.read_audio
    tts.read_audio = lambda text: (spoken.append(text), read(text))[1]
    session = FakeSession(tts)
    reader = Reader(session, OPTS)
    await reader.start(Source("a.txt", "Uno. Dos."))
    await _until(lambda: reader.state == "done")
    assert spoken == ["Uno.", "Dos."]
    assert session.frames and all(d == pytest.approx(220 / 22050) for d, _ in session.frames)
    await tts.aclose()
