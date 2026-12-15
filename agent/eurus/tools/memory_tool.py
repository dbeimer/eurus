"""
Memory tool — single-tool design inspired by NousResearch/hermes-agent.

One tool, three actions. Only `action` and `target` are required, so the model
can call memory(action='remove', target='user') first to LIST entries, then
call again with old_text to actually remove one.

Patrón: tools/memory_tool.py en hermes-agent original.
"""

from pathlib import Path
from typing import Literal

from livekit.agents import RunContext

from eurus.adapters.observability.logging import logger
from eurus.application import event_types as ET
from eurus.application.events import emit
from eurus.config.paths import MEMORY_DIR

# ─── Helpers internos ─────────────────────────────────────────────────────────


def _path_for(target: str) -> Path:
    return MEMORY_DIR / f"{target.upper()}.md"


def _read(target: str) -> str:
    path = _path_for(target)
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _list_entries(target: str) -> list[str]:
    """Lista las entradas bullet del archivo (sin el '- ' inicial)."""
    return [
        line.strip().lstrip("- ").strip()
        for line in _read(target).splitlines()
        if line.strip().startswith("- ")
    ]


def _render_entries(target: str) -> str:
    entries = _list_entries(target)
    if not entries:
        return f"{target.upper()} memory is empty."
    return "Current {} entries:\n{}".format(
        target.upper(),
        "\n".join(f"  - {e}" for e in entries),
    )


# ─── Acciones ─────────────────────────────────────────────────────────────────


async def _do_add(target: str, content: str) -> str:
    if not content.strip():
        return "Cannot add empty content. Provide the fact to remember."

    path = _path_for(target)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"# {target.upper()}\n", encoding="utf-8")

    current = path.read_text(encoding="utf-8")
    if content.strip() in current:
        return "Already in memory."

    path.write_text(current.rstrip() + f"\n- {content}\n", encoding="utf-8")
    await emit(ET.MEMORY_UPDATED, {"target": target, "action": "add", "content": content[:80]})
    logger.info("memory add | target={} content={}", target, content[:60])
    if target == "vocabulary":
        return "Saved to VOCABULARY. Speech recognition uses it from the next utterance."
    return f"Saved to {target.upper()}. Will be active next session."


async def _do_replace(target: str, old_text: str, content: str) -> str:
    if not old_text.strip():
        return _render_entries(target) + "\n\nCall again with old_text and content to replace."

    if not content.strip():
        return "Provide content (the new value to replace with)."

    path = _path_for(target)
    if not path.exists():
        return f"Section '{target.upper()}' not found."

    current = path.read_text(encoding="utf-8")
    if old_text not in current:
        return f"Couldn't find '{old_text[:40]}' in {target.upper()}.\n\n" + _render_entries(target)

    path.write_text(current.replace(old_text, content, 1), encoding="utf-8")
    await emit(ET.MEMORY_UPDATED, {"target": target, "action": "replace"})
    logger.info("memory replace | target={}", target)
    return "Updated. Will be active next session."


async def _do_remove(target: str, old_text: str) -> str:
    if not old_text.strip():
        return _render_entries(target) + "\n\nCall again with old_text to delete one."

    path = _path_for(target)
    if not path.exists():
        return f"Section '{target.upper()}' not found."

    current = path.read_text(encoding="utf-8")
    if old_text not in current:
        return f"Couldn't find '{old_text[:40]}' in {target.upper()}.\n\n" + _render_entries(target)

    new_lines = [line for line in current.splitlines() if old_text not in line]
    path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    await emit(ET.MEMORY_UPDATED, {"target": target, "action": "remove"})
    logger.info("memory remove | target={}", target)
    return "Removed. Will be active next session."


# ─── Tool unificada (la única que ve el LLM) ──────────────────────────────────


async def memory(
    context: RunContext,
    action: Literal["add", "replace", "remove"],
    target: Literal["user", "memory", "vocabulary"],
    content: str = "",
    old_text: str = "",
) -> str:
    """
    Save, update, or remove durable information in persistent memory.
    Memory survives across sessions and is injected into every future turn.
    Keep entries compact and focused on facts that will still matter later.

    WHEN TO SAVE (do this proactively, don't wait to be asked):
    - User shares a preference, habit, or personal detail (name, role, timezone, language)
    - User corrects you or says "remember this" / "don't do that again"
    - You discover something about the environment (OS, tools, project structure)
    - You learn a convention or workflow specific to this user's setup
    - You identify a stable fact useful again in future sessions

    PRIORITY: user preferences and corrections > environment facts > procedural knowledge.
    The most valuable memory prevents the user from having to repeat themselves.

    DO NOT save (these are the most common mistakes):
    - Observations about current conversation: "User asked X, indicating Y"
    - Inferences/guesses about user state
    - Task progress, session outcomes, completed-work logs
    - PR/issue numbers, commit SHAs, "fixed bug X", "Phase N done", file counts
    - Anything stale in 7 days. THE TEST: still true and useful in a week?
    If you've solved a reusable problem, save it as a SKILL, not a memory.

    Write as DECLARATIVE FACTS, not instructions or observations:
        OK:  "User prefers concise voice responses"
        OK:  "Project uses pytest with xdist"
        NO:  "Always respond concisely"  (imperative — goes in a skill)
        NO:  "User asked for clarification" (session moment, not durable)

    THREE TARGETS:
    - 'user': who the user is — name, role, preferences, communication style, goals
    - 'memory': your notes — environment facts, project conventions, tool quirks
    - 'vocabulary': one proper noun or jargon term per entry, spelled exactly (e.g. "TaskHub").
      Speech recognition reads it on every utterance, so it is active immediately. Add a term
      when the user corrects a misheard name or introduces a new person, company or product.

    ACTIONS:
    - add: insert a new entry (provide `content`).
    - replace: update an existing entry (provide `old_text` to find it, `content` for the \
new value).
    - remove: delete an entry (provide `old_text` to find it).

    If you don't remember exactly what's saved, call with action+target only and you'll
    get the current entries listed back so you can identify what to change.

    SKIP: trivial/obvious info, things easily re-discovered, raw dumps, temporary task state.

    Args:
        action: 'add', 'replace', or 'remove'.
        target: 'user', 'memory' or 'vocabulary'.
        content: The new entry text. Required for 'add' and 'replace'.
        old_text: Short unique substring identifying an existing entry.
                  Required for 'replace' and 'remove'. Empty = list entries first.
    """
    if action == "add":
        return await _do_add(target, content)
    elif action == "replace":
        return await _do_replace(target, old_text, content)
    elif action == "remove":
        return await _do_remove(target, old_text)
    else:
        return f"Unknown action '{action}'. Use 'add', 'replace', or 'remove'."
