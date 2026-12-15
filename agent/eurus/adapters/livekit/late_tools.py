"""Tool results nobody spoke: a slow tool finishes after the user moved on (a new turn started
while it ran, saw it "in progress" and answered that). LiveKit commits the result to the chat
but no reply says it. Every result that asks for a reply waits here, in the proactive queue,
until an assistant message starts after it; if none does, Eurus picks the request back up with
the result when it is free and the user is quiet. General: any tool, not one in particular."""

from __future__ import annotations

import asyncio
import time

from loguru import logger

from eurus.adapters.livekit.proactive import queue_for
from eurus.application.proactive import Entry, Source

SOURCE = "tool"
HOLD = 2.0  # LiveKit's own tool reply starts well within this; only then is a result "late"
INSTRUCTIONS = (
    "These tool results arrived after the conversation moved on, so the user has not heard "
    "them yet: {names}. They are above in the conversation. Answer the user's pending request "
    "with them now, briefly and in their language; if that request also asked for an action "
    "(a file, a window), do it. Do not apologize for the delay."
)


class LateResults(Source):
    def __init__(self, runtime) -> None:
        self.runtime = runtime

    async def deliver(self, batch: list[Entry]):
        names = ", ".join(dict.fromkeys(e.kind for e in batch))
        logger.info("Late tool results | {}", names)
        try:
            handle = self.runtime.session.generate_reply(
                instructions=INSTRUCTIONS.format(names=names)
            )
        except Exception as exc:
            logger.warning("Late tool results not spoken | {}", exc)
            return None
        return handle, False


def _queue(runtime):
    queue = queue_for(runtime)
    if SOURCE not in queue.sources:
        queue.sources[SOURCE] = LateResults(runtime)
    return queue


def track(runtime, event) -> None:
    """After `function_tools_executed`: wait for each result that asks for a reply."""
    from eurus.adapters.livekit.session import is_ack  # same rule as the ack-only reply skip

    pending = [
        (call, out)
        for call, out in zip(event.function_calls, event.function_call_outputs)
        if getattr(out, "reply_required", True) and not is_ack(out)
    ]
    if not pending:
        return
    queue = _queue(runtime)
    for call, out in pending:
        key = getattr(call, "call_id", None) or id(call)
        entry = Entry(
            SOURCE,
            call.name,
            key,
            (out.output or "")[:300],
            data=time.time(),
            subject=SOURCE,
            origin=(key,),  # one call, one topic
            hold=HOLD,
        )
        asyncio.ensure_future(queue.post(entry))
    # Nothing else may poke the queue if Eurus is already idle when the result lands.
    asyncio.get_running_loop().call_later(HOLD + 0.1, queue.poke)


def spoken(runtime, item) -> None:
    """An assistant message that started after a result has said it (or moved past it)."""
    queue = getattr(runtime, "proactive", None)
    if queue is None:
        return
    started = getattr(item, "created_at", None) or time.time()
    for entry in [e for e in queue.entries if e.source == SOURCE and e.stage == "received"]:
        if started >= entry.data:
            queue.entries.remove(entry)
