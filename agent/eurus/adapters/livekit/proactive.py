"""The proactive queue on a LiveKit session: its voice port, the plain-text source and the
one shared instance per runtime (eurus/application/proactive.py)."""

from __future__ import annotations

import json
import time

from loguru import logger

from eurus.agent.tool_search import NOTICE, told_line
from eurus.application.mailbox import Merge
from eurus.application.proactive import TAG, Entry, ProactiveQueue, Source

STALE_TEXT = "(aviso antiguo, pide detalles si los quieres)"
# How to tell any notice is in the fixed prompt (NOTICES_GUIDANCE); each delivery only points at
# its lines, which start with `[notification]`.
NOTICE_INSTRUCTIONS = (
    "{count} new notice(s) for the user, in arrival order, as `[notification]` lines.{items}\n\n"
    "Tell them now, as «Notices» says."
)
CONTINUES_NOTE = (
    "\n\nThis continues what you were just saying about the same topic: add only what is new, "
    "with no greeting or recap of what you already said."
)
CUT_NOTE = (
    "\n\nWhat you were saying was cut off because the state changed: acknowledge it in one "
    "brief, natural transition and carry on with the current state."
)


URGENT_NOTE = (
    "\n\nThis is urgent, but the user decides when. Do not tell it yet: say in one sentence what "
    "it is about and ask whether to see it now or leave it for later. If they say now, read "
    "`state` with part `notices` and tell it; if later, it stays there for the summary."
)
OVERDUE_NOTE = (
    "\n\nThe user has not answered your last question yet: after this, remind them of it in a "
    "few words."
)


def notice_notes(batch: list[Entry]) -> str:
    """What the instruction adds when the batch continues or replaces what was being said, is
    urgent, or comes after a question of Eurus that went unanswered."""
    if any(e.priority == "urgent" for e in batch):
        return URGENT_NOTE
    overdue = OVERDUE_NOTE if any(e.overdue for e in batch) else ""
    if any(e.cut for e in batch):
        return CUT_NOTE + overdue
    return (CONTINUES_NOTE if any(e.continues for e in batch) else "") + overdue


def notice_key(entry: Entry) -> str:
    return f"{entry.source}:{entry.key}"


def notice_extra(entries: list[Entry], about: str) -> dict:
    """`extra` of the history message that keeps these notices whole until they are told."""
    return {NOTICE: {"keys": [notice_key(e) for e in entries], "about": about, "told": False}}


def about(source: Source, entry: Entry) -> str:
    """Who and what a notice is about, for its line of the index."""
    parts = [source.name(entry), source.topic(entry)]
    return " · ".join(dict.fromkeys(p for p in parts if p)) or entry.source


def mark_told(runtime, entry: Entry) -> bool:
    """The user heard the notice whole: its message may go to the index (`index_told`). False
    when the history does not keep it."""
    key = notice_key(entry)
    for item in runtime.agent.chat_ctx.items:
        notice = (getattr(item, "extra", None) or {}).get(NOTICE) or {}
        if key in notice.get("keys", ()):
            notice["told"] = True
            return True
    return False


class LiveKitVoice:
    def __init__(self, runtime) -> None:
        self.runtime = runtime

    def is_safe(self) -> bool:
        session = self.runtime.session
        speech = session.current_speech
        return (
            not self.runtime.stopped.is_set()  # closing session: say()/generate_reply() raise
            and not getattr(self.runtime, "client_away", False)  # its app is restarting
            # Dictating: notices wait; ending it pokes the queue.
            and not getattr(getattr(self.runtime, "agent", None), "dictation", False)
            and session.agent_state == "listening"
            # The SDK reports "listening" before it clears the just-finished speech.
            and (speech is None or speech.done())
            and session.user_state != "speaking"
            # A guest has the conversation (docs/guests.md): Eurus's notices wait for it.
            and getattr(session, "current_agent", None)
            in (None, getattr(self.runtime, "agent", None))
        )

    def speech(self):
        speech = self.runtime.session.current_speech
        return speech if speech is not None and not speech.done() else None

    def wake(self) -> None:
        """A notice always wakes Eurus; the mic is the user's alone."""
        wake = getattr(self.runtime, "wake", None)
        if wake is not None:
            wake.set_awake(True)


class TextSource(Source):
    """Any source without its own: the model says the batch's lines."""

    def __init__(self, runtime) -> None:
        self.runtime = runtime

    def merge(self, old: Entry, new: Entry) -> Merge:
        """A client notice with `supersedes` replaces the previous one of its origin."""
        if _supersedes(new):
            return Merge(new, obsolete=True)
        return super().merge(old, new)

    def contradicts(self, playing: Entry, new: Entry) -> bool:
        return _supersedes(new)

    def topic(self, entry: Entry) -> str | None:
        return entry.kind

    def name(self, entry: Entry) -> str | None:
        return entry.source

    def ref(self, entry: Entry) -> str | None:
        return entry.data.get("ref") if isinstance(entry.data, dict) else None

    def body(self, entry: Entry) -> str:
        return STALE_TEXT if entry.stage == "stale" else entry.text

    async def on_stage(self, entry: Entry, stage: str) -> None:
        """Told: its line stays in the history, so Eurus knows what it was and finds the rest."""
        if stage != "spoken":
            return
        try:
            if mark_told(self.runtime, entry):
                return
            agent = self.runtime.agent
            ctx = agent.chat_ctx.copy()
            line = told_line(time.time(), about(self, entry), entry.text or self.body(entry))
            ctx.add_message(role="user", content=f"{TAG} {line}", extra={NOTICE: {"indexed": True}})
            await agent.update_chat_ctx(ctx)
        except Exception as exc:
            logger.warning("Notice not indexed | {}", exc)

    async def deliver(self, batch: list[Entry]):
        queue = self.runtime.proactive
        items = "\n".join(queue.line(e) for e in batch)
        instructions = NOTICE_INSTRUCTIONS.format(count=len(batch), items=f"\n\n{items}")
        try:
            handle = self.runtime.session.generate_reply(
                instructions=instructions + notice_notes(batch), tool_choice="none"
            )
        except Exception as exc:
            logger.warning("Notice not spoken | {}", exc)
            return None
        return handle, False


def _supersedes(entry: Entry) -> bool:
    return isinstance(entry.data, dict) and bool(entry.data.get("supersedes"))


def _notifier(runtime, room):
    """`on_spoken`: tells the client once per delivered batch (docs/notifications.md)."""

    async def on_spoken(batch: list[Entry]) -> None:
        first = batch[0]
        payload = {
            "source": first.source,
            "kind": first.kind,
            "key": first.key if isinstance(first.key, str) else list(first.key),
            "text": "\n".join(e.text for e in batch if e.text),
            "ref": runtime.proactive.source(first.source).ref(first),
        }
        if isinstance(first.data, dict) and first.data.get("run"):
            payload["routine"] = first.data["run"]
        try:
            await room.local_participant.perform_rpc(
                destination_identity=next(iter(room.remote_participants.values())).identity,
                method="proactiveNotice",
                payload=json.dumps(payload, ensure_ascii=False),
                response_timeout=3.0,
            )
        except Exception as exc:
            logger.warning("proactiveNotice failed | {}", exc)
        else:
            logger.info("proactiveNotice sent | key={}", payload["key"])

    return on_spoken


def _summary(runtime, queue: ProactiveQueue) -> None:
    """What waits for the summary is a part of the live state: the brain reads it with `state`
    and tells it when the moment fits."""
    agent = getattr(runtime, "agent", None)
    if isinstance(getattr(agent, "live_take", None), dict):
        agent.live["notices"] = queue.digest_lines
        agent.live_take["notices"] = queue.take_digest


def queue_for(runtime, room=None) -> ProactiveQueue:
    """The runtime's queue, created on first use and fed by the session events. `room` (when
    given on creation) makes it tell the client about each delivered batch."""
    queue = getattr(runtime, "proactive", None)
    if queue is not None:
        _summary(runtime, queue)
        if room is not None and queue.on_spoken is None:  # created earlier without the room
            queue.on_spoken = _notifier(runtime, room)
        return queue

    async def emit(kind: str, payload: dict) -> None:
        await runtime.bus.emit(kind, payload, conversation_id=runtime.state.conversation_id)

    queue = ProactiveQueue(
        LiveKitVoice(runtime),
        emit,
        TextSource(runtime),
        _notifier(runtime, room) if room is not None else None,
        getattr(runtime, "mailbox_defaults", None),
    )
    queue.focus_window = getattr(runtime, "focus_window", queue.focus_window)
    queue.answer_wait = float(getattr(runtime, "answer_wait", queue.answer_wait))
    runtime.proactive = queue
    session = runtime.session
    _summary(runtime, queue)

    @session.on("conversation_item_added")
    def _item(event) -> None:
        item = getattr(event, "item", None)
        if getattr(item, "role", None) == "assistant":
            queue.on_reply(getattr(item, "text_content", None) or "")

    @session.on("agent_state_changed")
    def _state(event) -> None:
        if getattr(event, "new_state", None) == "listening":
            queue.on_listening()

    @session.on("user_state_changed")
    def _user_state(event) -> None:
        if getattr(event, "new_state", None) == "speaking":
            queue.on_user_speaking()

    @session.on("user_input_transcribed")
    def _transcript(event) -> None:
        if getattr(event, "is_final", False):
            queue.on_user_turn()

    return queue
