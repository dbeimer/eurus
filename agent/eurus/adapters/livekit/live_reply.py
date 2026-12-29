"""Direct mode with a code session (docs/code-agents.md, «Modo puente»): its answer is spoken
while it writes it, and what the user says over a running turn cuts it when they mean that."""

from __future__ import annotations

import asyncio
import re

from loguru import logger

from eurus.adapters.livekit.speech_stream import Speakable, SpeechStream, say_unwritten
from eurus.application.proactive import Entry, Source

SOURCE = "live_reply"
SUB = "voice"  # this viewer of the session, in the ACP host
SENTENCE = re.compile(r"[.!?…。！？\n]+(?=\s|$)")
SLACK = 300  # characters past the cap to look for the end of the sentence
# Typed in the panel, answered on screen, or a flow's: never announced either.
NOT_READ = ("direct-", "turn-seen-", "flow-")


class LiveReply(Source):
    quiet = True  # the finished turn's notice leaves the events

    def __init__(self, voice, judge=None) -> None:
        self.voice, self.judge = voice, judge  # AcpVoice; VoiceJudge of the whole turn
        voice.queue.sources[SOURCE] = self
        self.session: str | None = None
        self.told: tuple[str, str] | None = None  # (session, turnId) whose answer was spoken
        self.cut: str | None = None  # session whose turn the user's words cut
        self.seq = 0
        self._judging: asyncio.Task | None = None
        self.stream: SpeechStream | None = None
        self._reset()

    def _reset(self) -> None:
        self.turn: str | None = None
        self.joined = False  # in the middle of a message: that one is read whole at the end
        self.task = self.step = ""  # what the judge knows about the turn
        self.said: list[str] = []  # by the user during this turn
        self._new_message()

    def _new_message(self) -> None:
        if self.stream is not None:
            self.stream.close()
        self.stream, self.filter = None, Speakable()
        self.size, self.muted, self.full = 0, False, False

    # -- following the session --------------------------------------------------------------------

    async def follow(self, session: str | None) -> None:
        """Starts viewing `session` (again, after a reconnection); None stops."""
        old, self.session = self.session, session
        self._stop_judging()
        if session != old:
            self._silence()
        self._reset()
        core = self.voice.core
        try:
            if old is not None and old != session:
                await core.call("detach", id=old, sub=SUB)
            if session is not None:
                state = await core.call("attach", id=session, sub=SUB)
                for update in state.get("replay") or []:
                    self._note(update)
                self.joined = state.get("busy") is True
        except Exception as exc:  # the answer is read at the end, as without a viewer
            logger.warning("Puente | respuesta en vivo no disponible | {}", exc)
        if self.judge is not None and (session is None) != (old is None):
            await (self.judge.warm() if session is not None else self.judge.close())

    def on_event(self, msg: dict) -> None:
        """Core listener; not a coroutine, so the pieces keep their order."""
        if msg.get("sub") != SUB or msg.get("id") != self.session or self.session is None:
            return
        if msg.get("ev") == "turn_ended":
            self._turn_ended(msg)
        elif msg.get("ev") == "update":
            update = msg.get("update") or {}
            self._note(update)
            turn = msg.get("turnId")
            if not turn or turn.startswith(NOT_READ):
                return
            if turn != self.turn:
                self._new_message()
                self.turn, self.muted, self.joined = turn, self.joined, False
            kind, content = update.get("sessionUpdate"), update.get("content")
            if kind == "tool_call":  # what was written so far is a message; questions may go now
                self._new_message()
            elif kind == "agent_message_chunk" and isinstance(content, dict):
                if content.get("type") == "text":
                    self._write(str(content.get("text") or ""))

    def _note(self, update: dict) -> None:
        kind, content = update.get("sessionUpdate"), update.get("content")
        if kind == "user_message_chunk" and isinstance(content, dict) and content.get("text"):
            self.task, self.step = str(content["text"])[:600], ""
        elif kind == "tool_call":
            self.step = str(update.get("title") or "")[:300]

    def _turn_ended(self, msg: dict) -> None:
        turn = msg.get("turnId")
        if turn == self.turn and self.size:
            self.told = (self.session, turn)
        self._stop_judging()
        self._new_message()
        self.said, self.turn, self.joined = [], None, False

    # -- speaking ---------------------------------------------------------------------------------

    def _write(self, text: str) -> None:
        text = self.filter.feed(text)
        if not text or self.muted:
            return
        cap = self.voice.cfg["spoken_cap"]
        if self.size + len(text) <= cap:
            return self._push(text)
        if not self.full:  # up to the end of the sentence that reaches the cap
            at = max(cap - self.size, 0)
            end = SENTENCE.search(text, max(at - 1, 0))
            if end is None and self.size + len(text) < cap + SLACK:
                return self._push(text)
            stop = end.end() if end is not None else at
            self._push(text[:stop])
            self.full, text = True, text[stop:]
        if text.strip():  # the whole answer stays in `recall`
            self._push(" " + self.voice.cfg["phrases"]["more"])
            self.stream.close()
            self.muted = True

    def _push(self, text: str) -> None:
        self.size += len(text)
        if self.stream is not None and not self.stream.closed:
            self.stream.push(text)
            return
        self.stream = SpeechStream(text)
        self.seq += 1
        # `continues`: no grace, the user is waiting for this answer.
        entry = Entry(SOURCE, "speech", f"l{self.seq}", text, data=self.stream, continues=True)
        self._posting = asyncio.create_task(self.voice.queue.post(entry))

    async def deliver(self, batch: list[Entry]):
        async def read():
            for entry in batch:
                async for chunk in entry.data.read():
                    yield chunk

        try:
            # The agent's, not Eurus': out of its transcript and history; a cut is not repeated.
            return say_unwritten(self.voice.runtime.session, read()), True
        except RuntimeError as exc:  # the session is closing
            logger.warning("Puente | no se dijo | {}", exc)
            return None

    async def on_stage(self, entry: Entry, stage: str) -> None:
        if stage == "dropped" and entry.data is self.stream:
            self.muted = True  # the user cut this message; the next one of the turn is read

    def done(self) -> None:
        self.voice.queue.voice.wake()  # like any notice: the user can answer without the name

    def _silence(self) -> None:
        """What was written and not said yet no longer matters."""
        self.muted = True
        if self.stream is not None:
            self.stream.close()
        queue = self.voice.queue
        for entry in [e for e in queue.entries if e.source == SOURCE and not e.playing]:
            queue.mailbox.remove(entry)

    # -- interrupting ------------------------------------------------------------------------------

    def heard(self, text: str) -> None:
        """Said over a running turn; it waits in the outbox whatever the verdict. A new phrase
        cancels the evaluation in progress: all of them are judged together, the last one rules."""
        if self.judge is None or self.session is None:
            return
        self._stop_judging()
        self.said.append(text)
        self._judging = asyncio.create_task(self._judge(self.session))

    async def _judge(self, session: str) -> None:
        work = f"{self.task}\nCurrent step: {self.step or 'writing or thinking'}"
        if await self.judge.cuts("\n".join(self.said), work):
            self._silence()
            self.cut = session  # its cancelled notice hands the words over
            await self.voice.cancel_turn(session)

    def _stop_judging(self) -> None:
        if self._judging is not None:
            self._judging.cancel()
            self._judging = None

    def ended(self, session: str) -> bool:
        """The turn's notice arrived; True if the user's words cut it."""
        if session != self.session:
            return False
        self._stop_judging()
        self.said = []
        cut, self.cut = self.cut == session, None
        return cut
