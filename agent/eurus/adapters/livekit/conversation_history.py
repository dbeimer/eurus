"""The client's «Conversaciones» window: the saved conversations, and resuming one of them
(docs/conversations.md).

History, not the live context: these RPC read the per-conversation files of
`application/context_files.py` and switch the session to one of them. What the current
conversation has loaded (prompt, tools) is `context_view.py`.
"""

from __future__ import annotations

import json

from loguru import logger

from eurus.adapters.livekit.conversation_context import PREVIOUS_CONTEXT
from eurus.application import context_files

PICKED_INSTRUCTIONS = (
    "The user picked a previous conversation to resume from the client; its context is now in "
    "your history. Present it in two or three sentences, in its language, then continue. "
    "Sessions and windows it names are history, not open now."
)


def register(participant, runtime, on_reset=None) -> None:
    """RPC `conversationList`, `conversationRead` and `conversationResume`."""

    def known() -> dict[str, dict]:
        return {c["id"]: c for c in context_files.listing()}

    async def conversation_list(data) -> str:
        return json.dumps({"ok": True, "conversations": context_files.listing()})

    async def conversation_read(data) -> str:
        """One conversation in full: its summary and its event lines."""
        picked = json.loads(data.payload or "{}").get("id")
        entry = known().get(picked)  # also keeps the id from being a path
        if entry is None:
            return json.dumps({"ok": False, "code": "not_found"})
        return json.dumps(
            {
                "ok": True,
                **entry,
                "summary": context_files.summary(picked),
                "events": context_files.events(picked),
            }
        )

    async def conversation_resume(data) -> str:
        """Close the current conversation (with its summary) and continue in the picked file."""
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
        agent = runtime.agent
        ctx = agent.chat_ctx.copy()
        text = context_files.read(picked).partition("\n")[2].strip()
        ctx.add_message(role="system", content=[PREVIOUS_CONTEXT.format(text=text)])
        await agent.update_chat_ctx(ctx)
        logger.info("Conversation resumed from the client's list | id={}", picked)
        runtime.session.generate_reply(instructions=PICKED_INSTRUCTIONS)
        return json.dumps({"ok": True, "code": "resumed"})

    participant.register_rpc_method("conversationList", conversation_list)
    participant.register_rpc_method("conversationRead", conversation_read)
    participant.register_rpc_method("conversationResume", conversation_resume)
