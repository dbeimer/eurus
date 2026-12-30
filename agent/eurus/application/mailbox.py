"""Mailbox: what Eurus has pending, whether notices to say or messages to deliver.

One `Entry` type and one store. An entry knows what it is about (`subject`, `origin`), how long
it waits (`hold`), when it dies (`expires`) and, through its owner, how to merge with another of
the same `origin` and whether it is still valid right before leaving (`check`). The mailbox never
compares texts. Stdlib only: the owner (`Owner`) and the event sink come in from outside.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Hashable
from dataclasses import dataclass, field
from typing import Any, Literal

log = logging.getLogger(__name__)

LIMIT = 8  # waiting reports per source; the oldest is dropped
CHECK_TIMEOUT = 1.0  # seconds an owner may take to check an entry before it leaves


@dataclass(eq=False)
class Entry:
    source: str  # origin: groups, clears and labels the events
    kind: str  # free text the source interprets
    key: Hashable  # unique per source; a repeated key is a duplicate
    text: str = ""
    # `digest` is never spoken on its own: it waits for the summary. `urgent` goes first and
    # only asks whether to see it now. A source's default comes from `mailbox.sources`.
    priority: Literal["question", "report", "digest", "urgent"] = "report"
    data: Any = None  # the source's own record
    received_at: float = field(default_factory=time.monotonic)
    stage: str = "received"  # received | spoken | stale | dropped
    attempts: int = 0
    asked: bool = False  # question put to the user; open until `resolve`
    subject: Hashable | None = None  # the thing it is about (session, run, terminal); def. source
    origin: Hashable | None = None  # the concrete topic: only equal origins merge; def. key
    hold: float | None = None  # seconds from first arrival before it may leave; None = default
    expires: float | None = None  # seconds from first arrival until it is dropped; None = never
    merges: int = 0  # entries absorbed into this one
    playing: bool = False  # being spoken now: nothing merges into it, it is not due again
    continues: bool = False  # extends what is being said (same origin): no grace
    cut: bool = False  # its arrival cut the previous announcement: say so, no grace
    overdue: bool = False  # said after a question of Eurus went unanswered: remind it

    def __post_init__(self) -> None:
        if self.subject is None:
            self.subject = self.source
        if self.origin is None:
            self.origin = self.key


@dataclass(frozen=True)
class Merge:
    entry: Entry  # what stays in the mailbox
    obsolete: bool = False  # True: the old one no longer counts (`superseded`), else `merged`


@dataclass(frozen=True)
class Keep:
    pass


@dataclass(frozen=True)
class Drop:
    pass


@dataclass(frozen=True)
class Replace:
    entry: Entry


Check = Keep | Drop | Replace


class Owner:
    """What the mailbox asks of whoever owns an entry. Defaults fit a plain source."""

    def ready(self, entry: Entry) -> bool:
        return True

    def merge(self, old: Entry, new: Entry) -> Merge:
        """Default: both contents, in arrival order, in the new entry."""
        new.text = f"{old.text}\n{new.text}" if old.text and new.text else old.text or new.text
        return Merge(new)

    async def check(self, entry: Entry) -> Check:
        return Keep()


Notify = Callable[[Entry, str, str | None], Awaitable[None]]  # entry, stage, reason


class Mailbox:
    def __init__(
        self,
        owner_of: Callable[[str], Owner],
        notify: Notify,
        defaults: dict[str, dict] | None = None,
        limit: int = LIMIT,
        by_subject: bool = False,
    ) -> None:
        self.owner_of, self.notify = owner_of, notify
        self.limit = limit  # waiting reports per source, or per subject with `by_subject`
        self.by_subject = by_subject
        self.defaults = defaults or {}  # per source: {"hold": s, "expires": s | None}
        self.entries: list[Entry] = []  # arrival order

    async def post(self, entry: Entry) -> bool:
        """Add an entry; False if its key is already waiting for that source."""
        if self.find(entry.source, entry.key) is not None:
            return False
        rule = self.defaults.get(entry.source, {})
        fallback = {**rule, **rule.get("kinds", {}).get(entry.kind, {})}
        if entry.hold is None:
            entry.hold = fallback.get("hold") or 0.0
        if entry.expires is None:
            entry.expires = fallback.get("expires")
        if entry.priority == "report":
            entry.priority = fallback.get("priority", "report")
        old = self._same_origin(entry)
        if old is None:
            self.entries.append(entry)
        else:
            merged = self.owner_of(entry.source).merge(old, entry)
            keep = merged.entry
            keep.received_at = old.received_at  # a burst must not hold itself back for ever
            keep.merges = old.merges + 1
            self.entries[self.entries.index(old)] = keep
            entry = keep
        await self.notify(entry, "received", None)
        if old is not None and entry is not old:  # an owner may fold the new one into the old
            old.stage = "dropped"
            await self.notify(old, "dropped", "superseded" if merged.obsolete else "merged")
        same = [
            e
            for e in self.entries
            if e.source == entry.source
            and e.priority == entry.priority != "question"
            and (not self.by_subject or e.subject == entry.subject)
        ]
        for extra in same[: max(0, len(same) - self.limit)]:
            await self.drop(extra, "limit")
        return True

    def _same_origin(self, entry: Entry) -> Entry | None:
        if entry.priority == "question":
            return None
        return next(
            (
                e
                for e in self.entries
                if e.source == entry.source
                and e.origin == entry.origin
                and e.priority == entry.priority
                and e.stage == "received"
                and not e.playing
            ),
            None,
        )

    def find(self, source: str, key: Hashable) -> Entry | None:
        return next((e for e in self.entries if e.source == source and e.key == key), None)

    def remove(self, entry: Entry) -> None:
        """Take an entry out without telling anyone (answered, spoken, withdrawn)."""
        if entry in self.entries:
            self.entries.remove(entry)

    async def drop(self, entry: Entry, reason: str) -> None:
        self.remove(entry)
        entry.stage = "dropped"
        await self.notify(entry, "dropped", reason)

    async def clear(self, source: str | None = None, reason: str = "cleared") -> None:
        gone = [e for e in self.entries if source is None or e.source == source]
        self.entries = [e for e in self.entries if e not in gone]
        for entry in gone:
            if entry.stage == "received":
                entry.stage = "dropped"
                await self.notify(entry, "dropped", reason)

    def ready(self, now: float | None = None) -> list[Entry]:
        """Reports that may leave: waiting, past their `hold`, and their owner agrees. The
        urgent ones first."""
        now = time.monotonic() if now is None else now
        return [
            e
            for e in sorted(self.entries, key=lambda e: e.priority != "urgent")
            if e.priority in ("report", "urgent")
            and e.stage == "received"
            and not e.playing
            and now - e.received_at >= (e.hold or 0.0)
            and self.owner_of(e.source).ready(e)
        ]

    async def sweep(self, now: float | None = None) -> None:
        """Drop what expired without leaving."""
        now = time.monotonic() if now is None else now
        for entry in [
            e
            for e in self.entries
            if e.expires is not None and e.stage == "received" and now - e.received_at >= e.expires
        ]:
            await self.drop(entry, "expired")

    def next_due(self, now: float | None = None) -> float | None:
        """Seconds until the next waiting entry leaves its `hold` or expires; None if none."""
        now = time.monotonic() if now is None else now
        due = []
        for e in self.entries:
            if e.stage != "received":
                continue
            if e.hold and now - e.received_at < e.hold:
                due.append(e.received_at + e.hold - now)
            if e.expires is not None:
                due.append(e.received_at + e.expires - now)
        return max(0.0, min(due)) if due else None

    async def verify(self, entry: Entry) -> Entry | None:
        """Ask the owner whether the entry still holds, right before it leaves. The entry to
        deliver, or None when it was dropped. A failing or slow check lets it through."""
        try:
            result = await asyncio.wait_for(self.owner_of(entry.source).check(entry), CHECK_TIMEOUT)
        except TimeoutError:
            log.warning("Mailbox check timed out | %s %s", entry.source, entry.key)
            return entry
        except Exception as exc:
            log.warning("Mailbox check failed | %s %s | %s", entry.source, entry.key, exc)
            return entry
        if isinstance(result, Drop):
            await self.drop(entry, "check")
            return None
        if isinstance(result, Replace) and entry in self.entries:
            new = result.entry
            new.received_at, new.stage, new.merges = entry.received_at, entry.stage, entry.merges
            self.entries[self.entries.index(entry)] = new
            return new
        return entry
