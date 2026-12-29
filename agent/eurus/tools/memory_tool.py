"""
Memory tool — single-tool design inspired by NousResearch/hermes-agent.

One tool, four actions. Only `action` and `target` are required, so the model
can call memory(action='remove', target='user') first to LIST entries, then
call again with old_text to actually remove one.

Patrón: tools/memory_tool.py en hermes-agent original.
"""

import asyncio
import re
from datetime import date, datetime
from pathlib import Path
from typing import Literal

from livekit.agents import RunContext

from eurus.adapters.note_files import NoteFiles
from eurus.adapters.observability.logging import logger
from eurus.application import event_types as ET
from eurus.application.events import emit
from eurus.config.paths import MEMORY_DIR
from eurus.tools.markdown_docs import write_document
from eurus.tools.recall_tool import TOOL_LIMIT, TOOL_PREVIEW, offload

USER_MEMORY_CAP = 1375
GLOBAL_MEMORY_CAP = 2200
CAPS = {"user": USER_MEMORY_CAP, "memory": GLOBAL_MEMORY_CAP}
ENTRY_SEPARATOR = "\n§\n"
DAY_PREFIX = re.compile(r"(\d{4}-\d{2}-\d{2}): ")

# ─── Helpers internos ─────────────────────────────────────────────────────────


def path_for(target: str) -> Path:
    return MEMORY_DIR / f"{target.upper()}.md"


def _read(target: str) -> str:
    path = path_for(target)
    return path.read_text(encoding="utf-8") if path.exists() else ""


def parse_entries(raw: str) -> list[str]:
    """Las entradas de un .md tipo lista de bullets, sin el '- ' inicial ni los títulos."""
    return [
        line.strip().lstrip("- ").strip()
        for line in raw.splitlines()
        if line.strip() and not line.startswith("#")
    ]


def _entries(target: str) -> list[str]:
    return parse_entries(_read(target))


def _bullets(entries: list[str]) -> str:
    return "\n".join(f"  - {e}" for e in entries)


def _render_entries(target: str) -> str:
    entries = _entries(target)
    if not entries:
        return f"{target.upper()} memory is empty."
    return f"Current {target.upper()} entries:\n{_bullets(entries)}"


def _split_day(entry: str) -> tuple[float, str]:
    prefix = DAY_PREFIX.match(entry)
    if prefix is None:
        return 0.0, entry
    try:
        return datetime.fromisoformat(prefix[1]).timestamp(), entry[prefix.end() :]
    except ValueError:
        return 0.0, entry


def archived() -> list[tuple[float, str]]:
    return [_split_day(entry) for entry in _entries("archive")]


def _chars(entries: list[str]) -> int:
    return len(ENTRY_SEPARATOR.join(entries))


def _fits_in_memory(content: str) -> bool:
    return _chars([*_entries("memory"), content]) <= GLOBAL_MEMORY_CAP


def _append(target: str, content: str) -> None:
    if target == "archive" and not DAY_PREFIX.match(content):
        content = f"{date.today()}: {content}"
    current = _read(target).rstrip() or f"# {target.upper()}"
    write_document(path_for(target), f"{current}\n- {content}\n")


def _when_it_counts(target: str) -> str:
    if target == "vocabulary":
        return "Speech recognition uses it from the next utterance."
    if target in ("archive", "note"):
        return "It is not loaded: memory_search finds it."
    used, cap = _chars(_entries(target)), CAPS[target]
    if used <= cap:
        return "You have it from now on."
    return (
        f"You have it from now on. {target.upper()} takes {used} of {cap} characters and always "
        "travels whole: merge or shorten entries with 'replace', and 'move' to the archive what "
        "is not needed in every conversation. Ask the user before moving something essential "
        "about them."
    )


def _find(target: str, old_text: str) -> tuple[str, str]:
    if not path_for(target).exists():
        return "", f"Section '{target.upper()}' not found."
    matches = [entry for entry in dict.fromkeys(_entries(target)) if old_text in entry]
    if len(matches) == 1:
        return matches[0], ""
    if matches:
        problem = f"{len(matches)} entries have '{old_text[:40]}'; use a longer old_text:"
        return "", f"{problem}\n{_bullets(matches)}"
    return "", f"Couldn't find '{old_text[:40]}' in {target.upper()}.\n\n{_render_entries(target)}"


def _drop(target: str, entry: str) -> None:
    lines = [line for line in _read(target).splitlines() if parse_entries(line) != [entry]]
    write_document(path_for(target), "\n".join(lines) + "\n")


# ─── Acciones ─────────────────────────────────────────────────────────────────


async def add_note(files: NoteFiles, project: str | None, title: str, content: str) -> str:
    if not content.strip():
        return "Cannot add an empty note. Provide its content."
    try:
        path = await asyncio.to_thread(files.create, title, content, project)
    except ValueError:
        return "Give the note a title: a few words to find it by."
    except FileExistsError as exc:
        return (
            f"The user already has a note with that name ({exc}) and notes are never rewritten. "
            "Use a title that says what is new, and link the other one with [[its name]]."
        )
    await emit(ET.MEMORY_UPDATED, {"target": "note", "action": "add", "content": path.stem[:80]})
    logger.info("memory add | target=note file={}", path)
    linked = f", linked from the card {project}" if project else ""
    return f"Saved as the note «{path.stem}» ({path}){linked}. {_when_it_counts('note')}"


async def _do_add(target: str, content: str) -> str:
    content = " ".join(content.split())
    if not content:
        return "Cannot add empty content. Provide the fact to remember."
    if content in _read(target):
        return "Already in memory."

    overflows = target == "memory" and not _fits_in_memory(content)
    if overflows:
        target = "archive"
        if content in _read(target):
            return "Already in the archive; MEMORY is full."
    _append(target, content)
    await emit(ET.MEMORY_UPDATED, {"target": target, "action": "add", "content": content[:80]})
    logger.info("memory add | target={} content={}", target, content[:60])
    if overflows:
        return (
            "MEMORY is full, so it was saved to ARCHIVE: kept, and memory_search finds it. If it "
            "is needed in every conversation, 'move' a less needed MEMORY entry to the archive "
            "and then move this one with to='memory'."
        )
    return f"Saved to {target.upper()}. {_when_it_counts(target)}"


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

    write_document(path, current.replace(old_text, content, 1))
    await emit(ET.MEMORY_UPDATED, {"target": target, "action": "replace"})
    logger.info("memory replace | target={}", target)
    return f"Updated. {_when_it_counts(target)}"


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
    content = _split_day(entry)[1] if target == "archive" else entry
    if content not in _entries(to):
        if to == "memory" and not _fits_in_memory(content):
            return "MEMORY is full: 'move' a less needed entry to the archive first."
        _append(to, content)
    _drop(target, entry)
    await emit(ET.MEMORY_UPDATED, {"target": target, "action": "move", "content": content[:80]})
    logger.info("memory move | {} -> {}", target, to)
    return f"Moved to {to.upper()}. {_when_it_counts(to)}"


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
        out = await _do_add(target, content)
    elif action == "replace":
        out = await _do_replace(target, old_text, content)
    elif action == "remove":
        out = await _do_remove(target, old_text)
    elif action == "move":
        out = await _do_move(target, old_text, to)
    else:
        out = f"Unknown action '{action}'. Use 'add', 'replace', 'remove' or 'move'."
    return offload(out, preview=TOOL_PREVIEW, limit=TOOL_LIMIT)
