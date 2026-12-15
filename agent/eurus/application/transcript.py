"""The active conversation on disk, so a client that restarts itself can pick it up.

One JSON list of [role, text] pairs. Saved after every message, emptied on reset and on any
start that does not ask to resume. Only the desktop client asks (`resume` in room metadata).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from loguru import logger  # application layer: no adapter imports

from eurus.application import event_types as ET
from eurus.config.paths import project_path

PATH = project_path("storage/conversation.json")
LIMIT = 40


def configure(path: str | Path, limit: int) -> None:
    global PATH, LIMIT
    PATH, LIMIT = project_path(path), limit


def save(messages) -> None:
    """Atomic write; a failure is logged, never raised into the conversation."""
    try:
        PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps([list(m) for m in messages], ensure_ascii=False))
        os.replace(tmp, PATH)
    except OSError as exc:
        logger.warning("Transcript not saved | {}", exc)


def load() -> list[tuple[str, str]]:
    try:
        data = json.loads(PATH.read_text())
    except (OSError, ValueError):
        return []
    return [(str(r), str(t)) for r, t in data if r in ("user", "assistant") and str(t).strip()]


def clear() -> None:
    save([])


def wants_resume(metadata: str | None) -> bool:
    try:
        return json.loads(metadata or "{}").get("resume") is True
    except (ValueError, AttributeError):
        return False


async def restore(runtime, messages: list[tuple[str, str]]) -> int:
    """Put the last `LIMIT` saved messages into the model history and the visible state."""
    pairs = messages[-LIMIT:]
    agent = runtime.agent
    ctx = agent.chat_ctx.copy()
    for role, text in pairs:
        ctx.add_message(role=role, content=text)
    await agent.update_chat_ctx(ctx)
    # Realtime may silently drop remote inserts; same check as reset_context.
    rt = getattr(getattr(runtime.session, "_activity", None), "_rt_session", None)
    if rt is not None:
        remote = {item.id for item in rt.chat_ctx.items}
        if any(item.id not in remote for item in ctx.items):
            logger.warning("Transcript partially restored | the server kept fewer messages")
    for role, text in pairs:
        runtime.state.message(role, text)
    await runtime.bus.emit(ET.SESSION_RETRIEVED, {"messages": len(pairs)})
    return len(pairs)
