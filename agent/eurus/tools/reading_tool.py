"""Reading tool: reads a long text aloud with the local TTS engine, outside the conversation.

Nothing read here reaches the model, the saved transcript or the client transcription: the
reader synthesizes the audio itself and plays it with `say("", audio=...)`. See docs/reading.md.
"""

import asyncio
import contextlib
import re
import time

from livekit import rtc
from loguru import logger

from eurus.tools.files_tool import FileError, resolve_allowed

LOCAL_TTS = (
    "phonon",
    "pocket_tts",
    "macos_tts",
)  # providers whose loaded engine the reader can drive
SAMPLE_RATE = 24000  # PCM16 mono default; an engine may declare its own `sample_rate`
LOOKAHEAD = 1000  # chars buffered past the position, so a paged source loads ahead
ABBREVIATIONS = frozenset(
    "sr sra srta dr dra d dña ud uds vd vds etc pág págs p pp núm art cap fig vol ed ej "
    "aprox tel av avda mr mrs ms st vs".split()
)
_SPACE = re.compile(r"\s*")
_STOPS = tuple(".?!;:…,")
_CLOSERS = "\"'”’»)]"
_END = re.compile(r"[.?!;…]+[\"'”’»)\]]*(?=\s)|\n[^\S\n]*\n")


class ReadingError(Exception):
    """A reading that cannot start or go on; the message is safe to hand to the model."""


def load_text(path: str, opts: dict, roots: list[str]) -> tuple[str, str]:
    """Return (name, text) of a UTF-8 text file under the allowed roots."""
    try:
        target = resolve_allowed(path, roots)
    except FileError as exc:
        raise ReadingError(str(exc)) from None
    if target.stat().st_size > opts["max_file_mb"] * 1024 * 1024:
        raise ReadingError(f"file is larger than {opts['max_file_mb']} MB")
    text = target.read_bytes().decode("utf-8", errors="replace")
    if "\x00" in text or text.count("�") > len(text) / 100:
        raise ReadingError("not a text file")
    if not text.strip():
        raise ReadingError("the file is empty")
    return target.name, text


def _abbreviation(text: str, dot: int) -> bool:
    """True when the period at `dot` closes an abbreviation or an initial ("Sr.", "J.")."""
    word = re.search(r"[^\W\d_]+$", text[max(0, dot - 12) : dot])
    return bool(word) and (len(word.group()) == 1 or word.group().lower() in ABBREVIATIONS)


def sentences(text: str, start: int = 0, limit: int = 120):
    """Yield (offset, sentence) from `start`; the pieces concatenate back to the text.

    Cuts after strong punctuation followed by whitespace, or at a paragraph break. A sentence
    longer than `limit` is cut at its last comma or, failing that, its last space.
    """
    pos = start
    while pos < len(text):
        end = len(text)
        for match in _END.finditer(text, pos):
            if match.group().startswith(".") and _abbreviation(text, match.start()):
                continue
            end = _SPACE.match(text, match.end()).end()
            break
        if len(text[pos:end].rstrip()) > limit:
            window = text[pos : pos + limit]
            cut = window.rfind(", ") + 2 if ", " in window else window.rfind(" ") + 1
            end = pos + (cut or limit)  # a single word longer than the limit is split
        yield pos, text[pos:end]
        pos = end


class Source:
    """What the reader reads: a name and a text. A paged source grows `text` in `more`."""

    follow = None  # optional `async (offset, sentence)`, called when a sentence starts

    def __init__(self, name: str, text: str):
        self.name, self.text, self.done = name, text, True

    @property
    def size(self) -> str:
        return f"{len(self.text)} chars"

    def percent(self, offset: int) -> int:
        return round(100 * offset / max(1, len(self.text)))

    def spoken(self, sentence: str) -> str:
        return sentence

    async def more(self) -> None:
        self.done = True


class Reader:
    """One reading per session. States: idle, reading, interrupted, paused, done.

    `interrupted` is a reading the user spoke over that resumes by itself once the session is
    at rest; `paused` waits for `continue_`.
    """

    def __init__(self, session, opts: dict, *, clock=time.monotonic, can_play=lambda: True):
        self.session, self.opts, self.clock = session, opts, clock
        self.can_play = can_play  # False where no audio device is open (console in text mode)
        self.state, self.source, self.offset = "idle", None, 0
        self._task = None
        self._follows: set[asyncio.Task] = set()

    # ── tool actions: every result is metadata only ────────────────────────────────────────

    def _tts(self):
        tts = self.session.tts
        resources = getattr(tts, "resources", None)  # DeferredTTS until the voice is prepared
        if resources is not None:
            tts = resources.components[1] if resources.components else None
        return tts if hasattr(tts, "read_audio") else None

    def _audible(self) -> bool:
        """There is somewhere to play: text mode counts, a console without a device does not."""
        return self.can_play() and self.session.output.audio is not None

    async def _voice(self) -> None:
        """Text mode defers loading the voice: the first reading loads the same engine."""
        if not self._audible():
            raise ReadingError("there is no audio output to read aloud in this mode")
        resources = getattr(self.session.tts, "resources", None)
        if resources is not None and resources.components is None:
            try:
                await resources.prepare()
            except Exception as exc:  # native loader errors may carry paths or credentials
                logger.error("Reading voice not prepared | {}", type(exc).__name__)
        if self._tts() is None:
            raise ReadingError("the local voice could not be prepared")

    async def start(self, source: Source, offset: int = 0) -> str:
        await self._voice()
        await self.stop()
        self.source, self.offset, self.state = source, offset, "reading"
        self._task = asyncio.create_task(self._run())
        return self.status()

    async def pause(self) -> str:
        if self.state not in ("reading", "interrupted"):
            return self.status()
        await self._halt()
        self.state = "paused"
        return self.status()

    async def continue_(self) -> str:
        if self.state == "paused":
            await self._voice()
            self.state = "reading"
            self._task = asyncio.create_task(self._run())
        return self.status()

    async def stop(self) -> str:
        await self._halt()
        self.state, self.source, self.offset = "idle", None, 0
        return self.status()

    def status(self) -> str:
        if self.source is None:
            return f"{self.state}: no reading"
        source = self.source
        # Interrupted without auto_resume waits for "continue" like a pause.
        state = self.state
        if state == "interrupted" and not self.opts["auto_resume"]:
            state = "paused"
        return f'{state}: "{source.name}", {source.size}, {source.percent(self.offset)} % read'

    # ── playback ───────────────────────────────────────────────────────────────────────────

    async def _halt(self) -> None:
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        for follow in tuple(self._follows):
            follow.cancel()

    async def _run(self) -> None:
        name = self.source.name
        try:
            while not await self._play():
                # The audio output went away meanwhile (console switched to text mode):
                # without it a `say` ends at once and would pass for the end of the document.
                if not self.opts["auto_resume"] or not self._audible():
                    self.state = "paused"
                    return
                self.state = "interrupted"
                await self._rest()
                if not self._audible():
                    self.state = "paused"
                    return
                self.state = "reading"
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # The cause may be a native or RPC error; the model only learns that it stopped.
            logger.error("Reading failed | {}", type(exc).__name__)
            self.state = "paused"
            self._tell(f'The reading of "{name}" stopped because of an error and is paused')
            return
        self.state, self.source, self.offset = "done", None, 0
        self._tell(f'The reading tool finished reading "{name}" aloud, to the end')

    def _tell(self, fact: str) -> None:
        # Eurus says it in its own words, through the normal path; no document content.
        self.session.generate_reply(
            instructions=f"{fact}. Tell the user in one short sentence, in their language."
        )

    async def _sentences(self, start: int):
        source, pos = self.source, start
        limit = getattr(self._tts(), "options", {}).get("segment_chars", 120)
        while True:
            while not source.done and len(source.text) - pos <= LOOKAHEAD:
                await source.more()
            if pos >= len(source.text):
                return
            offset, sentence = next(sentences(source.text, pos, limit))
            yield offset, sentence
            pos = offset + len(sentence)

    async def _follow(self, source: Source, offset: int, sentence: str) -> None:
        try:
            await source.follow(offset, sentence)
        except Exception as exc:  # a closed viewer never stops the voice
            logger.debug("Reading follow failed | {}", type(exc).__name__)

    async def _play(self) -> bool:
        """Play from `offset` in one continuous `say`; True when the document ended."""
        tts, source, lead = self._tts(), self.source, self.opts["lead_seconds"]
        marks: list[tuple[float, int]] = []  # (audio second where a sentence starts, offset)
        started = None
        failure = None
        # Synthesis runs ahead of playback through this queue, across sentence boundaries, so
        # the voice does not stop at each full stop while the next sentence is synthesized.
        # ponytail: fixed depth (~2.5 s of 40 ms chunks); size it from lead_seconds if needed.
        queue: asyncio.Queue = asyncio.Queue(maxsize=64)

        async def produce():
            try:
                async for offset, sentence in self._sentences(self.offset):
                    spoken = source.spoken(sentence).strip()
                    if not spoken:
                        continue
                    # A heading or a paragraph without a stop still ends a sentence: give the
                    # synthesizer the full stop so it closes the phrase instead of running on.
                    if sentence.endswith("\n") and spoken.rstrip(_CLOSERS)[-1:] not in _STOPS:
                        spoken += "."
                    await queue.put(("mark", offset, sentence))
                    async with contextlib.aclosing(tts.read_audio(spoken)) as audio:
                        async for pcm in audio:
                            await queue.put(("pcm", pcm))
                await queue.put(("end",))
            except Exception as exc:
                await queue.put(("error", exc))

        async def frames():
            nonlocal started, failure
            sent = 0.0
            while True:
                item = await queue.get()
                if item[0] == "end":
                    return
                if item[0] == "error":
                    failure = item[1]
                    raise failure
                if item[0] == "mark":
                    _, offset, sentence = item
                    marks.append((sent, offset))
                    if source.follow is not None:
                        task = asyncio.create_task(self._follow(source, offset, sentence))
                        self._follows.add(task)
                        task.add_done_callback(self._follows.discard)
                    continue
                pcm = item[1]
                if started is None:
                    started = self.clock()
                frame = rtc.AudioFrame(
                    pcm, getattr(tts, "sample_rate", SAMPLE_RATE), 1, len(pcm) // 2
                )
                yield frame
                sent += frame.duration
                # The room output takes frames without backpressure and the engine runs
                # faster than real time: pace against the clock.
                ahead = sent - (self.clock() - started) - lead
                if ahead > 0:
                    await asyncio.sleep(ahead)

        producer = asyncio.create_task(produce())

        # Text mode keeps the session's audio output off so Eurus's replies stay silent. The
        # speech task picks its output when it starts, so the output is on for that one step
        # only: the reading sounds and the replies still do not.
        output = self.session.output
        silent = not output.audio_enabled
        if silent:
            output.set_audio_enabled(True)
        try:
            handle = self.session.say("", audio=frames(), add_to_chat_ctx=False)
            await asyncio.sleep(0)
        finally:
            if silent:
                output.set_audio_enabled(False)
        try:
            await handle.wait_for_playout()
        finally:
            producer.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await producer
            if failure is None and (handle.interrupted or not handle.done()):
                # Resume at the start of the sentence that was sounding: never skip text.
                played = self.clock() - started if started is not None else 0.0
                heard = [offset for second, offset in marks if second <= played]
                self.offset = heard[-1] if heard else self.offset
                if not handle.done():
                    handle.interrupt()
        if failure is not None:
            raise failure
        return not handle.interrupted

    async def _rest(self) -> None:
        """Wait until the user's turn is over: nobody speaking, no reply playing or queued.

        ponytail: 100 ms polling plus a fixed quiet margin that covers the gap between end of
        speech and the turn commit (STT, end of turn); hook the session's turn events if the
        margin proves too short or feels long.
        """
        session, quiet_since = self.session, None
        while True:
            busy = (
                session.user_state == "speaking"
                or session.agent_state in ("thinking", "speaking")
                or session.current_speech is not None
            )
            now = self.clock()
            if busy:
                quiet_since = None
            elif quiet_since is None:
                quiet_since = now
            elif now - quiet_since >= self.opts["resume_delay_seconds"]:
                return
            await asyncio.sleep(0.1)
