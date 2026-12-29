"""The client's history: the saved conversations, whole, and going back to one
(docs/conversations.md).

These RPC read the per-conversation files of `application/context_files.py`, switch the session
to one of them and compact the current one. What the current conversation has loaded (prompt,
tools) is `context_view.py`.
"""

from __future__ import annotations

import json

from loguru import logger

from eurus.adapters.livekit.conversation_context import (
    PREVIOUS_CONTEXT,
    compact,
    is_long,
    load_history,
)
from eurus.application import context_files

PART_CHARS = 6000  # of ASCII JSON: escaped again it stays under an RPC reply's 15 KiB

# Only for a conversation without messages (saved by an older Eurus): the model presents it.
PICKED_INSTRUCTIONS = (
    "The user picked a previous conversation to resume from the client; its context is now in "
    "your history. Present it in two or three sentences, in its language, then continue. "
    "Sessions and windows it names are history, not open now."
)


def register(participant, runtime, on_reset=None) -> None:
    """RPC `conversationList`, `conversationRead`, `conversationResume`, `conversationDelete`,
    `conversationCompact`."""

    reading: dict[str, str] = {}  # id → the document being sent in parts

    def known() -> dict[str, dict]:
        return {c["id"]: c for c in context_files.listing()}

    async def conversation_list(data) -> str:
        return json.dumps({"ok": True, "conversations": context_files.listing()})

    async def conversation_read(data) -> str:
        """One conversation in full, as a JSON document sent in parts: `part`, and `next` (the
        `offset` to ask for) until it is null."""
        asked = json.loads(data.payload or "{}")
        picked, offset = asked.get("id"), int(asked.get("offset") or 0)
        entry = known().get(picked)  # also keeps the id from being a path
        if entry is None:
            return json.dumps({"ok": False, "code": "not_found"})
        # The document as it was at the first part: the current one may grow between parts.
        doc = reading.get(picked) if offset else None
        if doc is None:
            doc = json.dumps(
                {
                    **entry,
                    "summary": context_files.summary(picked),
                    "events": context_files.events(picked),
                    "messages": context_files.messages(picked),
                }
            )
            reading.clear()  # ponytail: one reader at a time (the main window)
            reading[picked] = doc
        end = offset + PART_CHARS
        return json.dumps(
            {"ok": True, "part": doc[offset:end], "next": end if end < len(doc) else None}
        )

    async def conversation_resume(data) -> str:
        """Leave the current conversation as it is and go back to the picked one."""
        picked = json.loads(data.payload or "{}").get("id")
        entry = known().get(picked)
        if entry is None:
            return json.dumps({"ok": False, "code": "not_found"})
        if entry["current"]:
            return json.dumps({"ok": True, "code": "unchanged"})
        if on_reset is not None:
            await on_reset()
        if not runtime.interaction.launch("reset"):
            return json.dumps({"ok": False, "code": runtime.state.result.code})
        await runtime.interaction.task
        if runtime.state.result.code != "reset_complete":
            return json.dumps({"ok": False, "code": runtime.state.result.code})
        context_files.start(picked)
        if await load_history(runtime, picked):  # as it was: nothing to summarize or to say
            logger.info("Conversation opened from the client's list | id={}", picked)
            if is_long(picked):  # the window shows it whole; the model goes on from its summary
                runtime.request_compact("resume")
            return json.dumps({"ok": True, "code": "resumed"})
        agent = runtime.agent
        ctx = agent.chat_ctx.copy()
        text = context_files.read(picked).partition("\n")[2].strip()
        ctx.add_message(role="system", content=[PREVIOUS_CONTEXT.format(text=text)])
        await agent.update_chat_ctx(ctx)
        context_files.message("summary", text)  # what it goes on from, the next time too
        logger.info("Conversation resumed from the client's list | id={}", picked)
        runtime.session.generate_reply(instructions=PICKED_INSTRUCTIONS)
        return json.dumps({"ok": True, "code": "resumed"})

    async def conversation_delete(data) -> str:
        """Deletes a saved conversation from the history; never the current one."""
        picked = json.loads(data.payload or "{}").get("id")
        entry = known().get(picked)  # also keeps the id from being a path
        if entry is None:
            return json.dumps({"ok": False, "code": "not_found"})
        if entry["current"]:
            return json.dumps({"ok": False, "code": "current"})
        context_files.forget(picked)
        reading.pop(picked, None)
        await runtime.agent.memory_index.refresh()
        logger.info("Conversation deleted from the client's list | id={}", picked)
        return json.dumps({"ok": True, "code": "deleted"})

    async def conversation_compact(data) -> str:
        code = await compact(runtime)
        return json.dumps({"ok": code == "compacted", "code": code})

    participant.register_rpc_method("conversationCompact", conversation_compact)
    participant.register_rpc_method("conversationDelete", conversation_delete)
    participant.register_rpc_method("conversationList", conversation_list)
    participant.register_rpc_method("conversationRead", conversation_read)
    participant.register_rpc_method("conversationResume", conversation_resume)
