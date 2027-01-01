import asyncio
import os
from collections.abc import Callable
from datetime import date, datetime, time, timedelta

from eurus.adapters.cognee_memory import CogneeMemory, documents
from eurus.adapters.memory_index import DatedText, Hit, MemoryIndex, Sources, stamp_of
from eurus.application import context_files
from eurus.config import paths
from eurus.tools import memory_tool
from eurus.tools.notes import Notes
from eurus.tools.recall_tool import TOOL_LIMIT, TOOL_PREVIEW, offload

ARCHIVE = "archive"
MAX_LISTED = 20
COGNEE_PASSAGES = {"memory": 6, "notes": 3}
SPEAKERS = {"user": "Usuario", "assistant": "Eurus", "summary": "Resumen"}
UNSAID_NOTE = (
    "(In no saved text of the period: {words}. The matches only resemble the question: a name in"
    " that list was not talked about, and searching for it again will not find it.)"
)
WORDS_ONLY_NOTE = "(Searched by words only this time: other words may find more.)"


def open_index(
    embedder_factory: Callable[[], object] | None = None, model: str = ""
) -> MemoryIndex:
    return MemoryIndex(paths.MEMORY_INDEX_PATH, searchable, embedder_factory, model)


def open_cognee(use: list[str], notes: Notes) -> CogneeMemory | None:
    datasets = {
        "memory": lambda: documents(searchable(), split=ARCHIVE),
        "notes": lambda: documents(notes.files.sources()),
    }
    if not use:
        return None
    key = os.environ.get("EURUS_ANTHROPIC_API_KEY", "")
    return CogneeMemory(paths.COGNEE_DIR, {name: datasets[name] for name in use}, key)


def searchable() -> Sources:
    out = {}
    archive = memory_tool.path_for(ARCHIVE)
    if archive.exists():
        out[ARCHIVE] = (stamp_of(archive.stat()), memory_tool.archived)
    for conversation_id, path in context_files.saved().items():
        if conversation_id == context_files.active():
            stamp, said = f"{stamp_of(path.stat())} live", _said_before_compaction
        else:
            stamp, said = stamp_of(path.stat()), _said
        out[conversation_id] = (stamp, lambda said=said, c=conversation_id: said(c))
    return out


def _spoken(conversation_id: str) -> list[dict]:
    return [m for m in context_files.messages(conversation_id) if m["role"] in SPEAKERS]


def _said(conversation_id: str) -> list[DatedText]:
    return _exchanges(_spoken(conversation_id)) or _title_and_summary(conversation_id)


def _said_before_compaction(conversation_id: str) -> list[DatedText]:
    messages = _spoken(conversation_id)
    compactions = [i for i, m in enumerate(messages) if m["role"] == "summary"]
    return _exchanges(messages[: compactions[-1]]) if compactions else []


def _title_and_summary(conversation_id: str) -> list[DatedText]:
    parts = context_files.title(conversation_id), context_files.summary(conversation_id)
    at = context_files.saved()[conversation_id].stat().st_mtime
    return [(at, "\n".join(filter(None, parts)))]


def _exchanges(messages: list[dict]) -> list[DatedText]:
    out: list[DatedText] = []
    previous = None
    for message in messages:
        role, line = message["role"], _line(message)
        opens = role == "summary" or (role == "user" and previous != "user")
        if opens or not out:
            out.append((message["at"], line))
        else:
            at, text = out[-1]
            out[-1] = (at, f"{text}\n{line}")
        previous = role
    return out


def _line(message: dict) -> str:
    return f"{SPEAKERS[message['role']]}: {message['text']}"


async def memory_search(
    index: MemoryIndex,
    query: str = "",
    since: str = "",
    until: str = "",
    conversation: str = "",
    notes: Notes | None = None,
    where: str = "",
    note: str = "",
    cognee: CogneeMemory | None = None,
) -> str:
    if conversation:
        answer = _whole(conversation)
    elif note and notes:
        answer = await asyncio.to_thread(notes.read, note)
    else:
        answer = await _answer(index, query, since, until, notes, where, cognee)
    return offload(answer, preview=TOOL_PREVIEW, limit=TOOL_LIMIT)


async def _answer(
    index: MemoryIndex,
    query: str,
    since: str,
    until: str,
    notes: Notes | None,
    where: str,
    cognee: CogneeMemory | None,
) -> str:
    try:
        start, end = _midnight(since), _midnight(until, days_later=1)
    except (ValueError, OverflowError):
        return "since and until take a date (2026-12-18) or a number of days ago (7)."
    today = f"Today is {datetime.now():%A %Y-%m-%d}."
    if not query.strip():
        if notes and where == "notes":
            return f"{today} {await notes.changed(start, end)}"
        return f"{today} {await _period(index, start, end)}"
    graph = None if since or until else cognee  # cognee has no search by dates
    if notes and where == "notes":
        in_notes, by_meaning = await _from(graph, "notes", query, notes.index), True
        if not in_notes:
            in_notes, by_meaning = await notes.found(query, start, end)
        found = [in_notes or "Nothing found in the user's notes."]
    else:
        in_notes = ""
        if notes and where != "memory":
            in_notes = await _from(graph, "notes", query, notes.index)
            if not in_notes:
                in_notes, _ = await notes.found(query, start, end, sections=3, linked=1)
        if in_memory := await _from(graph, "memory", query, index):
            by_meaning, found = True, [in_memory]
        else:
            hits, by_meaning = await index.search(query, start, end, k=3 if in_notes else 6)
            found = ["Best matches first:", *map(_hit_text, hits)] if hits else ["Nothing found."]
        found += [in_notes] if in_notes else []
    if unsaid := await _unsaid(index, query, start, end, notes, where):
        found.append(UNSAID_NOTE.format(words=", ".join(unsaid)))
    return "\n\n".join([today, *found, *([] if by_meaning else [WORDS_ONLY_NOTE])])


async def _from(cognee: CogneeMemory | None, dataset: str, query: str, index: MemoryIndex) -> str:
    """What cognee's graph has of it. Empty: the index searches."""
    known = await cognee.found(dataset, query, COGNEE_PASSAGES[dataset]) if cognee else None
    if not known:
        return ""
    await index.prepare()  # `_unsaid` reads its words
    return f"In the user's {dataset}:\n{known}"


async def _unsaid(
    index: MemoryIndex,
    query: str,
    start: float | None,
    end: float | None,
    notes: Notes | None,
    where: str,
) -> list[str]:
    """The words of the query in none of the places searched."""
    searched = [] if notes and where == "notes" else [index]
    if notes and where != "memory":
        searched.append(notes.index)
    first, *others = [await place.unsaid(query, start, end) for place in searched]
    return [word for word in first if all(word in other for other in others)]


async def _period(index: MemoryIndex, start: float | None, end: float | None) -> str:
    found = [s for s in await index.sources_between(start, end) if s[0] != ARCHIVE]
    if not found:
        return "No saved conversation in that period."
    lines = ["Conversations, newest first:", *(_title_line(*s) for s in found[:MAX_LISTED])]
    if len(found) > MAX_LISTED:
        lines.append(f"({len(found) - MAX_LISTED} older ones not shown.)")
    return "\n".join(lines)


def _midnight(value: str, days_later: int = 0) -> float | None:
    value = value.strip()
    if not value:
        return None
    is_days_ago = value.isdigit() and len(value) < len("YYYYMMDD")
    day = date.today() - timedelta(days=int(value)) if is_days_ago else date.fromisoformat(value)
    return datetime.combine(day + timedelta(days=days_later), time()).timestamp()


def _heading(conversation_id: str, at: float) -> str:
    title = context_files.title(conversation_id)
    return (
        f"{datetime.fromtimestamp(at):%a %Y-%m-%d %H:%M} · conversation {conversation_id} «{title}»"
    )


def _title_line(conversation_id: str, at: float) -> str:
    summary = " ".join(context_files.summary(conversation_id).split())
    return f"- {_heading(conversation_id, at)}" + (f": {summary}" if summary else "")


def _hit_text(hit: Hit) -> str:
    if hit.source == ARCHIVE:
        return f"[{datetime.fromtimestamp(hit.at):%Y-%m-%d} · archive] {hit.text}"
    return f"[{_heading(hit.source, hit.at)}]\n{hit.text}"


def _whole(conversation_id: str) -> str:
    if conversation_id not in context_files.saved():
        return f"No saved conversation '{conversation_id}'."
    said = "\n".join(map(_line, _spoken(conversation_id)))
    return said or context_files.read(conversation_id)
