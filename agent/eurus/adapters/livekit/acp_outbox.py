"""The inbound queue of the code-agent sessions: what Eurus has to hand a busy session (or a
flow's stage message) and delivers, as one current order, when the session is free again.
A `Mailbox` owned here (docs/code-agents.md, «Cola de entradas»)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from eurus.application import event_types as ET
from eurus.application.mailbox import Drop, Entry, Keep, Mailbox, Merge, Owner

SOURCE = "acp_outbox"
OUTBOX_LIMIT = 8  # waiting messages per session; the oldest is dropped
SENT_MEMORY = 64  # delivered ids kept to answer `already_sent`
QUEUED_HEADER = (
    "Instrucciones acumuladas mientras trabajabas, en orden; si chocan, manda la última:"
)


def compose(texts: list[str]) -> str:
    """One message as is; several under the header, numbered, in arrival order."""
    if len(texts) == 1:
        return texts[0]
    return "\n".join([QUEUED_HEADER, *(f"{i}. {t}" for i, t in enumerate(texts, 1))])


class AcpOutbox(Owner):
    def __init__(
        self,
        emit: Callable[[str, dict], Awaitable[None]],
        labelled: Callable[[dict, str], dict],
        user_turn: Callable[[], int],
        is_active: Callable[[str], bool] = lambda run: True,
        on_user_drop: Callable[[Entry], Awaitable[None]] | None = None,
        limit: int = OUTBOX_LIMIT,
    ) -> None:
        self.emit, self.labelled, self.user_turn = emit, labelled, user_turn
        self.is_active, self.on_user_drop = is_active, on_user_drop
        self.open: set[str] | None = None  # sessions of the last listing; None = unknown
        self.box = Mailbox(lambda _: self, self._notify, limit=limit, by_subject=True)
        self.seq: dict[str, int] = {}  # session → last id number
        self.sent: dict[tuple[str, str], str | None] = {}  # (session, id) → turnId it went in

    # -- reading ------------------------------------------------------------------------------

    def pending(self, session: str | None = None) -> list[Entry]:
        return [
            e
            for e in self.box.entries
            if e.source == SOURCE and e.stage == "received" and session in (None, e.subject)
        ]

    def get(self, session: str, id: str) -> Entry | None:
        return next((e for e in self.pending(session) if e.key[1] == id), None)

    def __bool__(self) -> bool:
        return bool(self.pending())

    @staticmethod
    def turn_id(entries: list[Entry]) -> str | None:
        """The turnId a delivery must carry: a flow's message goes out as a flow turn."""
        return next((e.data["turn_id"] for e in reversed(entries) if e.data["turn_id"]), None)

    # -- owner hooks --------------------------------------------------------------------------

    def merge(self, old: Entry, new: Entry) -> Merge:
        """Two sends of one user turn to one session are one order split in two calls."""
        old.text = f"{old.text}\n{new.text}"
        if new.data["turn_id"]:
            old.data["turn_id"] = new.data["turn_id"]
        return Merge(old)

    async def check(self, entry: Entry):
        """Still worth delivering: the session is open and a flow's run is still running."""
        if self.open is not None and entry.subject not in self.open:
            return Drop()
        run = entry.data["run"]
        return Drop() if run and not self.is_active(run) else Keep()

    # -- changes ------------------------------------------------------------------------------

    async def add(
        self,
        session: str,
        text: str,
        turn_id: str | None = None,
        run: str | None = None,
        root: str | None = None,
    ) -> str:
        """Queue a message; its id (the one of the entry it joined, if it merged)."""
        origin = (session, "flow", run) if run else (session, self.user_turn())
        same = next((e for e in self.pending(session) if e.origin == origin), None)
        id = same.key[1] if same else f"q{self.seq.get(session, 0) + 1}"
        if same is None:
            self.seq[session] = self.seq.get(session, 0) + 1
        entry = Entry(
            SOURCE,
            "message",
            (session, id if same is None else f"{id}+"),  # unique per source; folded into `same`
            text,
            subject=session,
            origin=origin,
            data={"turn_id": turn_id, "run": run, "root": root},
        )
        await self.box.post(entry)
        return id

    async def replace(self, entry: Entry, text: str) -> None:
        """A correction: same id, same place."""
        entry.text = text
        await self._notify(entry, "replaced", None)

    async def remove(self, entry: Entry, reason: str = "user") -> None:
        await self.box.drop(entry, reason)

    async def withdraw(self, run: str, reason: str = "check") -> None:
        """A flow paused or ended: its messages still waiting never go."""
        for entry in [e for e in self.pending() if e.data["run"] == run]:
            await self.remove(entry, reason)

    async def set_open(self, open_ids: set[str]) -> None:
        """A valid listing: what waits for a closed session is dropped."""
        self.open = open_ids
        for entry in self.pending():
            await self.box.verify(entry)

    async def due(self, session: str) -> list[Entry]:
        """What waits for the session and still holds, right before it goes out."""
        checked = [await self.box.verify(e) for e in self.pending(session)]
        return [e for e in checked if e is not None]

    async def delivered(self, entries: list[Entry], text: str, turn_id: str | None) -> None:
        if not entries:
            return
        session = str(entries[0].subject)
        for entry in entries:
            self.box.remove(entry)
            self.sent[(session, entry.key[1])] = turn_id
        while len(self.sent) > SENT_MEMORY:
            del self.sent[next(iter(self.sent))]
        payload = {
            "stage": "sent",
            "session": session,
            "id": entries[0].key[1],
            "ids": [e.key[1] for e in entries],
            "text": text,
        }
        await self.emit(ET.CODE_AGENT_OUTBOX, self.labelled(payload, session))

    async def clear(self) -> None:
        """resetContext: the conversation starts over, the ids too. A flow's message survives
        like its run does (the engine waits for it)."""
        for entry in [e for e in self.pending() if not e.data["run"]]:
            await self.box.drop(entry, "cleared")
        self.seq = {
            s: n for s, n in self.seq.items() if any(e.subject == s for e in self.pending())
        }
        self.sent.clear()

    # -- events -------------------------------------------------------------------------------

    async def _notify(self, entry: Entry, stage: str, reason: str | None) -> None:
        stage = {"received": "queued"}.get(stage, stage)
        session = str(entry.subject)
        payload = {"stage": stage, "session": session, "id": entry.key[1], "text": entry.text}
        if reason is not None:
            payload["reason"] = reason
        await self.emit(ET.CODE_AGENT_OUTBOX, self.labelled(payload, session))
        if stage == "dropped" and reason == "check" and not entry.data["run"]:
            if self.on_user_drop is not None:  # the user asked for it: Eurus says it was not sent
                await self.on_user_drop(entry)
