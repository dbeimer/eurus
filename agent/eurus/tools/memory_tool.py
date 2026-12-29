"""
Memory tool — single-tool design inspired by NousResearch/hermes-agent.

One tool, four actions. Only `action` and `target` are required, so the model
can call memory(action='remove', target='user') first to LIST entries, then
call again with old_text to actually remove one.

Dos niveles (docs/memory.md): USER y MEMORY van enteros en el prompt; ARCHIVE crece sin límite
y se busca con `memory_search`. Nada pasa de un nivel a otro sin una llamada a `move`.

Patrón: tools/memory_tool.py en hermes-agent original.
"""

import re
from datetime import date, datetime
from pathlib import Path
from typing import Literal

from livekit.agents import RunContext

from eurus.adapters.observability.logging import logger
from eurus.application import event_types as ET
from eurus.application.events import emit
from eurus.config.paths import MEMORY_DIR
from eurus.tools.recall_tool import TOOL_LIMIT, TOOL_PREVIEW, offload

# Characters of each block of the prompt. USER is never refused nor cut, only warned about.
USER_MEMORY_CAP = 1375
GLOBAL_MEMORY_CAP = 2200
CAPS = {"user": USER_MEMORY_CAP, "memory": GLOBAL_MEMORY_CAP}
ENTRY_SEPARATOR = "\n§\n"  # between the entries of a block

DATED = re.compile(r"(\d{4}-\d{2}-\d{2}): ")  # an archived entry starts with its day

# ─── Helpers internos ─────────────────────────────────────────────────────────


def path_for(target: str) -> Path:
    return MEMORY_DIR / f"{target.upper()}.md"


def _read(target: str) -> str:
    path = path_for(target)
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
    listed = "Current {} entries:\n{}".format(
        target.upper(),
        "\n".join(f"  - {e}" for e in entries),
    )
    return offload(listed, preview=TOOL_PREVIEW, limit=TOOL_LIMIT)


def archived() -> list[tuple[float, str]]:
    """The archive's entries with the time of their day (0: written by hand, without one)."""
    out = []
    for entry in _list_entries("archive"):
        dated = DATED.match(entry)
        try:
            at = datetime.fromisoformat(dated[1]).timestamp() if dated else 0.0
        except ValueError:
            at = 0.0
        out.append((at, entry[dated.end() :] if at else entry))
    return out


def _used(target: str, *more: str) -> int:
    return len(ENTRY_SEPARATOR.join([*_list_entries(target), *more]))


def _append(target: str, content: str) -> None:
    if target == "archive" and not DATED.match(content):
        content = f"{date.today()}: {content}"
    path = path_for(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    current = _read(target).rstrip() or f"# {target.upper()}"
    path.write_text(f"{current}\n- {content}\n", encoding="utf-8")


def _saved(target: str) -> str:
    """What the model is told of a target it changed."""
    if target == "vocabulary":
        return "Speech recognition uses it from the next utterance."
    if target == "archive":
        return "It is not loaded: memory_search finds it."
    text, used, cap = "You have it from now on.", _used(target), CAPS[target]
    if used > cap:
        text += (
            f" {target.upper()} takes {used} of {cap} characters and always travels whole: merge "
            "or shorten entries with 'replace', and 'move' to the archive what is not needed in "
            "every conversation. Ask the user before moving something essential about them."
        )
    return text


def _find(target: str, old_text: str) -> tuple[str, str]:
    """The one entry with `old_text`, or why there is none: (entry, problem)."""
    if not path_for(target).exists():
        return "", f"Section '{target.upper()}' not found."
    found = [e for e in _list_entries(target) if old_text in e]
    if len(found) == 1:
        return found[0], ""
    if not found:
        return "", f"Couldn't find '{old_text[:40]}' in {target.upper()}.\n\n" + _render_entries(
            target
        )
    listed = "\n".join(f"  - {e}" for e in found)
    text = f"{len(found)} entries have '{old_text[:40]}'; use a longer old_text:\n{listed}"
    return "", offload(text, preview=TOOL_PREVIEW, limit=TOOL_LIMIT)


def _drop(target: str, entry: str) -> None:
    lines = [
        line
        for line in _read(target).splitlines()
        if not (line.strip().startswith("- ") and line.strip().lstrip("- ").strip() == entry)
    ]
    path_for(target).write_text("\n".join(lines) + "\n", encoding="utf-8")


# ─── Acciones ─────────────────────────────────────────────────────────────────


async def _do_add(target: str, content: str) -> str:
    content = " ".join(content.split())
    if not content:
        return "Cannot add empty content. Provide the fact to remember."
    if content in _read(target):
        return "Already in memory."

    full = target == "memory" and _used(target, content) > GLOBAL_MEMORY_CAP
    if full:
        target = "archive"
        if content in _read(target):
            return "Already in the archive; MEMORY is full."
    _append(target, content)
    await emit(ET.MEMORY_UPDATED, {"target": target, "action": "add", "content": content[:80]})
    logger.info("memory add | target={} content={}", target, content[:60])
    if full:
        return (
            "MEMORY is full, so it was saved to ARCHIVE: kept, and memory_search finds it. If it "
            "is needed in every conversation, 'move' a less needed MEMORY entry to the archive "
            "and then move this one with to='memory'."
        )
    return f"Saved to {target.upper()}. {_saved(target)}"


async def _do_replace(target: str, old_text: str, content: str) -> str:
    if not old_text.strip():
        return _render_entries(target) + "\n\nCall again with old_text and content to replace."

    if not content.strip():
        return "Provide content (the new value to replace with)."

    path = path_for(target)
    if not path.exists():
        return f"Section '{target.upper()}' not found."

    current = path.read_text(encoding="utf-8")
    if old_text not in current:
        return f"Couldn't find '{old_text[:40]}' in {target.upper()}.\n\n" + _render_entries(target)

    path.write_text(current.replace(old_text, content, 1), encoding="utf-8")
    await emit(ET.MEMORY_UPDATED, {"target": target, "action": "replace"})
    logger.info("memory replace | target={}", target)
    return f"Updated. {_saved(target)}"


async def _do_remove(target: str, old_text: str) -> str:
    if not old_text.strip():
        return _render_entries(target) + "\n\nCall again with old_text to delete one."

    entry, problem = _find(target, old_text)
    if problem:
        return problem
    _drop(target, entry)
    await emit(ET.MEMORY_UPDATED, {"target": target, "action": "remove"})
    logger.info("memory remove | target={}", target)
    return "Removed."


async def _do_move(target: str, old_text: str, to: str) -> str:
    if "vocabulary" in (target, to) or target == to:
        return "Move an entry between two of 'user', 'memory' and 'archive'."
    if not old_text.strip():
        return _render_entries(target) + "\n\nCall again with old_text to move one."

    entry, problem = _find(target, old_text)
    if problem:
        return problem
    content = DATED.sub("", entry, count=1) if target == "archive" else entry
    if content not in _list_entries(to):
        if to == "memory" and _used(to, content) > GLOBAL_MEMORY_CAP:
            return "MEMORY is full: 'move' a less needed entry to the archive first."
        _append(to, content)
    _drop(target, entry)  # after it is safe in its new place
    await emit(ET.MEMORY_UPDATED, {"target": target, "action": "move", "content": content[:80]})
    logger.info("memory move | {} -> {}", target, to)
    return f"Moved to {to.upper()}. {_saved(to)}"


# ─── Tool unificada (la única que ve el LLM) ──────────────────────────────────


async def memory(
    context: RunContext,
    action: Literal["add", "replace", "remove", "move"],
    target: Literal["user", "memory", "archive", "vocabulary"],
    content: str = "",
    old_text: str = "",
    to: Literal["user", "memory", "archive"] = "archive",
) -> str:
    """
    Save, update, or remove durable information in persistent memory.
    Memory survives across sessions. Keep entries compact and focused on facts that will still
    matter later.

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

    TARGETS:
    - 'user': always loaded, whole: who the user is, preferences, how they want you to work
    - 'memory': always loaded, with a size limit: the few notes needed in any conversation
    - 'archive': not loaded, no limit, found with memory_search: every other durable fact
    - 'vocabulary': one proper noun or jargon term per entry, spelled exactly (e.g. "TaskHub").
      Speech recognition reads it on every utterance, so it is active immediately. Add a term
      when the user corrects a misheard name or introduces a new person, company or product.

    ACTIONS:
    - add: insert a new entry (provide `content`).
    - replace: update an existing entry (provide `old_text` to find it, `content` for the \
new value).
    - remove: delete an entry (provide `old_text` to find it).
    - move: take an entry of `target` to another level (provide `old_text` and `to`).

    If you don't remember exactly what's saved, call with action+target only and you'll
    get the current entries listed back so you can identify what to change.

    SKIP: trivial/obvious info, things easily re-discovered, raw dumps, temporary task state.

    Args:
        action: 'add', 'replace', 'remove' or 'move'.
        target: 'user', 'memory', 'archive' or 'vocabulary'.
        content: The new entry text. Required for 'add' and 'replace'.
        old_text: Short unique substring identifying an existing entry.
                  Required for 'replace', 'remove' and 'move'. Empty = list entries first.
        to: Where 'move' takes the entry: 'archive' (default), 'memory' or 'user'.
    """
    if action == "add":
        return await _do_add(target, content)
    elif action == "replace":
        return await _do_replace(target, old_text, content)
    elif action == "remove":
        return await _do_remove(target, old_text)
    elif action == "move":
        return await _do_move(target, old_text, to)
    else:
        return f"Unknown action '{action}'. Use 'add', 'replace', 'remove' or 'move'."
