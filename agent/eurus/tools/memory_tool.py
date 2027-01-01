"""
Memory tool — single-tool design inspired by NousResearch/hermes-agent.

One tool, five actions. Only `action` is required, so the model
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
REVIEW_ID = 30  # characters of an entry that name it in 'review', and their step when not unique
REVIEW_TEXT = 120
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


def _fits(target: str, entries: list[str]) -> bool:
    """Within the limit, or no bigger than it is now: an overgrown block can still shrink."""
    cap = CAPS.get(target)
    return cap is None or _chars(entries) <= max(cap, _chars(_entries(target)))


def _texts(old_text: str | list[str]) -> list[str]:
    return [t for t in ([old_text] if isinstance(old_text, str) else old_text) if t.strip()]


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
        f"You have it from now on. {target.upper()} takes {used} of {cap} characters: at a calm "
        "moment offer the user once to tidy it (action 'review')."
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


def _drop(target: str, entry: str, new: str = "") -> None:
    """Take the entry out, or put `new` in its place."""
    lines = [
        f"- {new}" if parse_entries(line) == [entry] else line
        for line in _read(target).splitlines()
        if new or parse_entries(line) != [entry]
    ]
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
            f"The user already has a note with that name ({exc}) and its text is never rewritten. "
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

    full = "" if _fits(target, [*_entries(target), content]) else target
    if full:
        target = "archive"
        if content in _read(target):
            return f"Already in the archive; {full.upper()} is full."
    _append(target, content)
    await emit(ET.MEMORY_UPDATED, {"target": target, "action": "add", "content": content[:80]})
    logger.info("memory add | target={} content={}", target, content[:60])
    if full:
        return (
            f"{full.upper()} is full, so it was saved to ARCHIVE: kept, and memory_search finds "
            f"it. If it must always be present, merge it into a {full.upper()} entry with "
            "'replace', or 'move' a less needed one to the archive and then move this one with "
            f"to='{full}'."
        )
    return f"Saved to {target.upper()}. {_when_it_counts(target)}"


async def _do_replace(target: str, old_text: str, content: str) -> str:
    if not old_text.strip():
        return _render_entries(target) + "\n\nCall again with old_text and content to replace."

    if not content.strip():
        return "Provide content (the new value to replace with)."

    entry, problem = _find(target, old_text)
    if problem:
        return problem
    content = " ".join(content.split())
    day = DAY_PREFIX.match(entry) if target == "archive" else None
    if day and not DAY_PREFIX.match(content):
        content = day[0] + content
    if not _fits(target, [content if e == entry else e for e in _entries(target)]):
        return (
            f"{target.upper()} is full and this makes it longer: nothing changed. Shorten the new "
            "text, 'move' something to the archive first, or 'add' the new fact to the archive."
        )
    _drop(target, entry, content)
    await emit(ET.MEMORY_UPDATED, {"target": target, "action": "replace"})
    logger.info("memory replace | target={}", target)
    return f"Updated. {_when_it_counts(target)}"


async def _do_remove(target: str, old_text: str | list[str]) -> str:
    wanted = _texts(old_text)
    if not wanted:
        return _render_entries(target) + "\n\nCall again with old_text to delete one."

    removed, problems = 0, []
    for text in wanted:
        entry, problem = _find(target, text)
        if problem:
            problems.append(problem)
            continue
        _drop(target, entry)
        removed += 1
        await emit(ET.MEMORY_UPDATED, {"target": target, "action": "remove"})
    logger.info("memory remove | target={} removed={}", target, removed)
    done = ["Removed." if removed == 1 else f"Removed {removed}."] if removed else []
    return "\n".join([*done, *problems])


async def _do_move(target: str, old_text: str | list[str], to: str) -> str:
    if "vocabulary" in (target, to) or target == to:
        return "Move an entry between two of 'user', 'memory' and 'archive'."
    wanted = _texts(old_text)
    if not wanted:
        return _render_entries(target) + "\n\nCall again with old_text to move one."

    moved, problems = 0, []
    for text in wanted:
        entry, problem = _find(target, text)
        if problem:
            problems.append(problem)
            continue
        content = _split_day(entry)[1] if target == "archive" else entry
        if content not in _entries(to):
            if not _fits(to, [*_entries(to), content]):
                problems.append(
                    f"{to.upper()} is full: '{content[:40]}' stays in {target.upper()}. Merge "
                    "it into an entry with 'replace', or 'move' a less needed one out first."
                )
                continue
            _append(to, content)
        _drop(target, entry)
        moved += 1
        await emit(ET.MEMORY_UPDATED, {"target": target, "action": "move", "content": content[:80]})
    logger.info("memory move | {} -> {} moved={}", target, to, moved)
    count = "" if moved == 1 else f" {moved} entries"
    done = [f"Moved{count} to {to.upper()}. {_when_it_counts(to)}"] if moved else []
    return "\n".join([*done, *problems])


def _short_id(entry: str, entries: list[str]) -> str:
    """The start of the entry, as long as it takes to be in no other one: an `old_text`."""
    # ponytail: a prefix, not the first words; an entry that is the start of another has no id
    # of its own and gets itself whole.
    for size in range(REVIEW_ID, len(entry), REVIEW_ID):
        if sum(entry[:size] in other for other in entries) == 1:
            return entry[:size].strip()
    return entry


def _do_review() -> str:
    """What USER and MEMORY take, and what would have to leave for each to fit. Changes nothing."""
    out = []
    for target, cap in CAPS.items():
        entries = list(dict.fromkeys(_entries(target)))
        head = f"{target.upper()}: {_chars(entries)} of {cap} characters"
        rest, leaving = list(entries), []
        for entry in sorted(entries, key=len, reverse=True):
            if _chars(rest) <= cap:
                break
            rest.remove(entry)
            leaving.append(entry)
        if not leaving:
            out.append(f"{head}. Nothing to move.")
            continue
        rows = "\n".join(
            f'  - id "{_short_id(e, entries)}": {e[:REVIEW_TEXT]}{"…" * (len(e) > REVIEW_TEXT)}'
            for e in leaving
        )
        out.append(
            f"{head}. {len(leaving)} candidates for the archive, longest first; `id` is the "
            f"old_text for 'move':\n{rows}"
        )
    return "\n\n".join(out)


# ─── Tool unificada (la única que ve el LLM) ──────────────────────────────────


async def memory(
    context: RunContext,
    action: Literal["add", "replace", "remove", "move", "review"],
    target: Literal["user", "memory", "archive", "vocabulary"] = "archive",
    content: str = "",
    old_text: str | list[str] = "",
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
    - 'archive' (default): not loaded, no limit, found with memory_search: every durable fact
      that is not needed in almost any conversation
    - 'user': always loaded, limited: who the user is, preferences, how they want you to work
    - 'memory': always loaded, limited: the few notes needed in almost any conversation
    A new fact for 'user' or 'memory' is merged into the entry on the same subject with
    'replace'; one that does not fit is saved to the archive.
    - 'vocabulary': one proper noun or jargon term per entry, spelled exactly (e.g. "TaskHub").
      Speech recognition reads it on every utterance, so it is active immediately. Add a term
      when the user corrects a misheard name or introduces a new person, company or product.

    ACTIONS:
    - add: insert a new entry (provide `content`).
    - replace: update an existing entry (provide `old_text` to find it, `content` for the \
new value).
    - remove: delete an entry (provide `old_text` to find it).
    - move: take an entry of `target` to another level (provide `old_text` and `to`).
    - review: what 'user' and 'memory' take and which entries could go to the archive.

    If you don't remember exactly what's saved, call with action+target only and you'll
    get the current entries listed back so you can identify what to change.

    SKIP: trivial/obvious info, things easily re-discovered, raw dumps, temporary task state.

    Args:
        action: 'add', 'replace', 'remove', 'move' or 'review'.
        target: 'archive' (default), 'user', 'memory' or 'vocabulary'.
        content: The new entry text, replacing the whole entry. Required for 'add' and 'replace'.
        old_text: Short unique substring identifying an existing entry; 'move' and 'remove' also
                  take a list of them. Required for 'replace', 'remove' and 'move'. Empty = list
                  entries first.
        to: Where 'move' takes the entry: 'archive' (default), 'memory' or 'user'.
    """
    if action == "add":
        out = await _do_add(target, content)
    elif action == "replace" and not isinstance(old_text, str):
        out = "'replace' changes one entry: give one old_text."
    elif action == "replace":
        out = await _do_replace(target, old_text, content)
    elif action == "remove":
        out = await _do_remove(target, old_text)
    elif action == "move":
        out = await _do_move(target, old_text, to)
    elif action == "review":
        out = _do_review()
    else:
        out = f"Unknown action '{action}'. Use 'add', 'replace', 'remove', 'move' or 'review'."
    return offload(out, preview=TOOL_PREVIEW, limit=TOOL_LIMIT)
