"""Proactive speech queue: what Eurus says without a user turn, when, and in what order.

Any source posts entries here (Python `post`, or the client through the `notify` RPC). The
queue owns the common part: safe moment and grace, questions before reports, arrival order,
one source per delivery, retries, drops and clearing by source. Each source only decides how
its entries are spoken (`Source`). Stdlib only: the voice comes in through `VoicePort`.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Hashable
from typing import Any

from eurus.application.event_types import NOTICE
from eurus.application.mailbox import LIMIT, Entry, Mailbox, Owner
from eurus.application.ports import VoicePort

logger = logging.getLogger(__name__)
__all__ = ["Entry", "ProactiveQueue", "Source", "GRACE", "TTL", "LIMIT", "RETRIES"]

TAG = "[notification]"  # first word of the line each notice leaves in the model's history
FOCUS_WINDOW = 120.0  # seconds a subject stays in focus after the user addressed it by a tool
GRACE = 1.5  # seconds of silence after "listening" before an entry may start
TTL = 300.0  # older reports are marked `stale`; the source says them generically
RETRIES = 2  # re-deliveries after the entry itself got interrupted
ANSWER_WAIT = 10.0  # seconds nothing is said after Eurus asked the user something
CARD = "```eurus-card"  # a reply may end with a card after its question


class Source(Owner):
    """How one origin speaks its entries. Defaults fit a plain report source; `ready`,
    `merge` and `check` come from the mailbox owner."""

    quiet = False  # True: it neither wakes Eurus, nor shows as a notice, nor leaves events

    def contradicts(self, playing: Entry, new: Entry) -> bool:
        """`new` has the origin of what is being said: does it make it false? By rule, never
        by model. Default no: it continues."""
        return False

    def cuttable(self) -> bool:
        """False while the intervention in progress runs a tool: it must not be cut."""
        return True

    def topic(self, entry: Entry) -> str | None:
        """What the entry is about in the user's words (their order, the command, the flow)."""
        return None

    def name(self, entry: Entry) -> str | None:
        """How the subject is called the first time (project · agent, flow, terminal)."""
        return None

    def body(self, entry: Entry) -> str:
        return entry.text

    def bridged(self) -> set:
        """Subjects the user talks to directly right now."""
        return set()

    def open_subjects(self) -> set:
        """Every open subject of this source; the only one counts as in focus."""
        return set()

    def prefetch(self, batch: list[Entry]) -> None:
        """Called while Eurus still speaks, before the batch is due."""

    async def prepare(self, batch: list[Entry]) -> list[Entry]:
        """Last check before speaking; may drop entries or narrow the batch."""
        return batch

    async def deliver(self, batch: list[Entry]) -> tuple[Any, bool] | None:
        """Start speaking; (handle, interruption drops it) or None if nothing was spoken."""
        return None

    async def ask(self, entry: Entry) -> bool:
        """Start speaking one question; False if it could not be asked."""
        return False

    async def on_stage(self, entry: Entry, stage: str) -> None:
        pass

    def done(self) -> None:
        """The delivery finished playing (or was cancelled)."""

    def ref(self, entry: Entry) -> str | None:
        """What the entry points at (a session, a message) for clients; None if nothing."""
        return None


class ProactiveQueue:
    def __init__(
        self,
        voice: VoicePort,
        emit: Callable[[str, dict], Awaitable[None]],
        default: Source,
        on_spoken: Callable[[list[Entry]], Awaitable[None]] | None = None,
        defaults: dict[str, dict] | None = None,
    ) -> None:
        self.voice, self.emit, self.default = voice, emit, default
        self.on_spoken = on_spoken  # once per batch that finished without interruption
        self.sources: dict[str, Source] = {}
        self.mailbox = Mailbox(self.source, self._stage, defaults)
        self.playing: list[Entry] = []
        self.handle: Any = None  # of the delivery in progress, once `deliver` returned it
        self._cut: Entry | None = None  # the entry that asked to cut what plays
        self._self_cut = False  # the last interruption was ours, not the user's
        self.held: Callable[[str], bool] = lambda source: False  # sources that must wait now
        self.focus: tuple[Hashable, float] | None = None  # (subject, when the user addressed it)
        self.focus_window = FOCUS_WINDOW
        self.presented: set[Hashable] = set()  # subjects already named in this conversation
        self.user_turns = 0  # a change while an entry plays means the user moved on
        self.answer_wait = ANSWER_WAIT
        self._asked_at: float | None = None  # Eurus's last words were a question, still open
        self._spoke = asyncio.Event()  # cancels the grace wait
        self.task: asyncio.Task | None = None

    def source(self, name: str) -> Source:
        return self.sources.get(name, self.default)

    @property
    def entries(self) -> list[Entry]:
        """What waits, in arrival order (read-only view: change it through the queue)."""
        return self.mailbox.entries

    # -- publishing ---------------------------------------------------------------------------

    async def post(self, entry: Entry) -> bool:
        """Add an entry; False if its key is already waiting for that source."""
        if not await self.mailbox.post(entry):
            return False
        due = self.mailbox.next_due()
        if due is not None:  # a held or expiring entry needs a wake-up of its own
            asyncio.get_running_loop().call_later(due + 0.01, self.poke)
        self._meet_playing(entry)
        self.poke()
        return True

    def _meet_playing(self, entry: Entry) -> None:
        """Only an entry with the origin of what is being said touches it: it continues it, or
        (by the source's rule, outside a tool step) cuts it. Anything else waits its turn."""
        if entry.priority in ("question", "digest") or entry.playing:
            return
        same = [p for p in self.playing if p.source == entry.source and p.origin == entry.origin]
        if not same:
            return
        source = self.source(entry.source)
        if source.cuttable() and any(source.contradicts(p, entry) for p in same):
            entry.cut, self._cut = True, entry
            if self.handle is not None:
                self._interrupt()
        else:
            entry.continues = True

    def _interrupt(self) -> None:
        self._self_cut = True
        try:
            self.handle.interrupt()
        except Exception as exc:
            logger.warning("Own cut failed | {}", exc)

    def find(self, source: str, key: Hashable) -> Entry | None:
        return self.mailbox.find(source, key)

    def resolve(self, source: str, key: Hashable) -> None:
        """A question was answered or cancelled: what waited behind it may go."""
        entry = self.find(source, key)
        if entry is not None:
            self.mailbox.remove(entry)
        self.poke()

    async def drop(self, entry: Entry, reason: str = "user") -> None:
        await self.mailbox.drop(entry, reason)

    async def clear(self, source: str | None = None) -> None:
        """Empty the queue, or only the entries of one source."""
        if self.task is not None and (
            source is None or not self.playing or any(e.source == source for e in self.playing)
        ):
            self.task.cancel()
        await self.mailbox.clear(source, "cleared")
        if source is None:  # resetContext: nothing was presented in the new conversation
            self.focus, self.presented = None, set()
        if self.entries:
            self.poke()

    async def _stage(self, entry: Entry, stage: str, reason: str | None = None) -> None:
        entry.stage = stage
        payload = {
            "stage": stage,
            "source": entry.source,
            "kind": entry.kind,
            "key": entry.key if isinstance(entry.key, str) else list(entry.key),
            "text": entry.text,
        }
        if reason is not None:
            payload["reason"] = reason
        if not self.source(entry.source).quiet:
            await self.emit(NOTICE, payload)
        await self.source(entry.source).on_stage(entry, stage)

    # -- focus and format -----------------------------------------------------------------------

    def touch(self, subject: Hashable) -> None:
        """The user addressed `subject` through a tool: it is the focus and it is presented."""
        self.focus = (subject, time.monotonic())
        self.presented.add(subject)

    def in_focus(self, entry: Entry) -> bool:
        source = self.source(entry.source)
        if entry.subject in source.bridged():
            return True
        if self.focus and self.focus[0] == entry.subject and self.focus_window > 0:
            return time.monotonic() - self.focus[1] <= self.focus_window
        return source.open_subjects() == {entry.subject}

    def line(self, entry: Entry) -> str:
        """The `[notification]` line: the result alone for the subject in focus; else its topic,
        plus its name the first time; once presented, only the topic."""
        source = self.source(entry.source)
        body = source.body(entry)
        if self.in_focus(entry):
            return f"{TAG} {body}"
        topic, name = source.topic(entry), source.name(entry)
        lead = f"sobre «{topic}»" if topic else ""
        if name and entry.subject not in self.presented:
            lead = f"{lead} ({name})" if lead else name
        return f"{TAG} {lead}: {body}" if lead else f"{TAG} {body}"

    # -- session events -----------------------------------------------------------------------

    def on_listening(self) -> None:
        self.poke()

    def on_user_speaking(self) -> None:
        self._asked_at = None  # they are answering: the wait is over
        self._spoke.set()

    def on_user_turn(self) -> None:
        self.user_turns += 1
        self._asked_at = None
        self._spoke.set()

    def on_reply(self, text: str) -> None:
        """Eurus finished saying `text`: a question holds the queue until the user speaks or
        `answer_wait` runs out."""
        # ponytail: a closing "?" is the sign; a judge if it misses real questions.
        asked = text.split(CARD)[0].rstrip().endswith("?") and self.answer_wait > 0
        self._asked_at = time.monotonic() if asked else None
        if asked:
            asyncio.get_running_loop().call_later(self.answer_wait + 0.01, self.poke)

    def _awaiting(self) -> bool:
        """Eurus asked and the user still has time to answer."""
        return self._asked_at is not None and time.monotonic() - self._asked_at < self.answer_wait

    # -- summary ------------------------------------------------------------------------------

    def digest(self) -> list[Entry]:
        """What waits for the summary: never spoken by the queue, told when the brain reads it."""
        return [e for e in self.entries if e.priority == "digest" and e.stage == "received"]

    def digest_lines(self) -> list[str]:
        return [self.line(e).removeprefix(TAG).strip() for e in self.digest()]

    async def take_digest(self) -> None:
        """The brain read the summary to tell it: nothing of it waits any more."""
        for entry in self.digest():
            self.mailbox.remove(entry)
            await self._stage(entry, "spoken")

    # -- delivery -----------------------------------------------------------------------------

    def poke(self) -> None:
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._drain())

    def waiting(self) -> list[Entry]:
        return [e for e in self.mailbox.ready() if not self.held(e.source)]

    def _batch(self) -> list[Entry]:
        """The waiting reports of the oldest one's source: sources speak separately."""
        waiting = self.waiting()
        first = waiting[0] if waiting else None
        return [e for e in waiting if (e.source, e.priority) == (first.source, first.priority)]

    def _blocked(self) -> bool:
        """Reports wait while any question is open."""
        return any(e.priority == "question" and not self.held(e.source) for e in self.entries)

    def _question(self) -> Entry | None:
        """The oldest question not yet asked, while no asked one is still open."""
        questions = [
            e for e in self.entries if e.priority == "question" and not self.held(e.source)
        ]
        if any(q.asked for q in questions):
            return None
        return questions[0] if questions else None

    async def _drain(self) -> None:
        """One delivery attempt; the next trigger (listening, question resolved) retries."""
        await self.mailbox.sweep()
        if not self._batch() and not self._question():
            return
        speech = self.voice.speech()
        if speech is not None:
            batch = self._batch()
            if batch:
                self.source(batch[0].source).prefetch(batch)  # ready when the speech ends
            # "listening" is reported while the finished reply is still being closed out.
            await speech.wait_for_playout()
        if not self.voice.is_safe() or not (self._question() or self._batch()):
            return
        # What continues or cut what was playing goes straight after it, unless the user talks.
        quick = not self._question() and any(e.continues or e.cut for e in self._batch())
        urgent = any(e.priority == "urgent" for e in self._batch())
        if self._awaiting() and not quick and not urgent:
            return  # Eurus asked: `on_reply` left a wake-up for when the wait runs out
        self._spoke.clear()
        try:
            await asyncio.wait_for(self._spoke.wait(), 0 if quick else GRACE)
            return  # the user started talking: answer them first
        except TimeoutError:
            pass
        question = self._question()
        if question is not None and not urgent:
            if self.voice.is_safe():
                question.asked = await self.source(question.source).ask(question)
            return
        batch = self._batch()
        if not batch or (self._blocked() and not urgent) or not self.voice.is_safe():
            return
        source = self.source(batch[0].source)
        batch = await source.prepare(batch)
        batch = [e for e in [await self.mailbox.verify(e) for e in batch] if e is not None]
        if not batch or (self._blocked() and not urgent) or not self.voice.is_safe():
            return
        for entry in batch:  # the wait ran out unanswered: the notice reminds the question
            entry.overdue = self._asked_at is not None and time.monotonic() - self._asked_at < TTL
        now = time.monotonic()
        for entry in batch:
            if now - entry.received_at > TTL:
                await self._stage(entry, "stale")
        turns = self.user_turns
        # Playing is set before `deliver`: the model's latency is still "saying it".
        self.playing, self.handle, self._cut, self._self_cut = batch, None, None, False
        for entry in batch:
            entry.playing = True
        delivered = False
        try:
            delivery = await source.deliver(batch)
            if delivery is None:
                return
            delivered = True
            handle, cut_drops = delivery
            self.presented.update(e.subject for e in batch)
            self.handle = handle
            if self._cut is not None:  # the change arrived while `deliver` was preparing
                self._interrupt()
            await handle.wait_for_playout()  # covers a tool step and the spoken follow-up
        finally:
            cut, self_cut = self._cut, self._self_cut
            self.playing, self.handle, self._cut, self._self_cut = [], None, None, False
            for entry in batch:
                entry.playing = False
            if delivered:
                source.done()
        if not source.quiet:
            self.voice.wake()  # a notice wakes Eurus; the silence timer puts it back to sleep
        # The user moved on (a new message, or cut what had to be read once): never again.
        # Our own cut is neither: the entry that caused it carries what is still valid.
        moved_on = self.user_turns != turns or (handle.interrupted and cut_drops and not self_cut)
        spoken: list[Entry] = []
        for entry in batch:
            if entry not in self.entries:
                continue  # cleared meanwhile
            if self_cut and cut is not None:
                result = source.merge(entry, cut)  # what is still valid moves into the new one
                self.mailbox.remove(entry)
                await self._stage(entry, "dropped", "superseded" if result.obsolete else "merged")
            elif moved_on:
                await self.drop(entry, "user")
            elif not handle.interrupted and entry.priority == "urgent":
                # Only announced: it waits in the summary for "now" or for later.
                entry.priority, entry.overdue = "digest", False
            elif not handle.interrupted:
                self.mailbox.remove(entry)
                await self._stage(entry, "spoken")
                spoken.append(entry)
            else:
                entry.attempts += 1
                if entry.attempts > RETRIES:
                    await self.drop(entry, "user")
                elif entry.stage == "stale":
                    entry.stage = "received"
        if spoken and self.on_spoken is not None and not source.quiet:
            await self.on_spoken(spoken)
        if (not handle.interrupted or self_cut) and (self._batch() or self._question()):
            self.task = asyncio.create_task(self._drain())
