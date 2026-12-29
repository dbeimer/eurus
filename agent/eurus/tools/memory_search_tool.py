"""`memory_search`: the archive and the past conversations, by meaning, by date or whole.

What is always loaded (USER.md, MEMORY.md) is in the prompt and is not searched. Of the
current conversation only what a compaction took out of the model's context is. See
docs/memory.md.
"""

from datetime import date, datetime, time, timedelta

from eurus.adapters.memory_index import Hit, MemoryIndex, Text
from eurus.application import context_files
from eurus.config import paths
from eurus.tools import memory_tool
from eurus.tools.recall_tool import TOOL_LIMIT, TOOL_PREVIEW, offload

NOTES = "archive"
LISTED = 20  # conversations a period without a topic shows
SPEAKERS = {"user": "Usuario", "assistant": "Eurus", "summary": "Resumen"}


def open_index(embedder_factory=None, model: str = "") -> MemoryIndex:
    return MemoryIndex(paths.MEMORY_INDEX_PATH, sources, embedder_factory, model)


def sources() -> dict:
    out = {}
    path = memory_tool.path_for("archive")
    if path.exists():
        out[NOTES] = (_stamp(path), memory_tool.archived)
    for conversation_id, path in context_files.saved().items():
        live = conversation_id == context_files.active()
        out[conversation_id] = (
            f"{_stamp(path)}{' live' if live else ''}",
            lambda c=conversation_id, live=live: _exchanges(c, live),
        )
    return out


def _stamp(path) -> str:
    stat = path.stat()
    return f"{stat.st_mtime_ns} {stat.st_size}"


def _exchanges(conversation_id: str, live: bool) -> list[Text]:
    """What the user said with what was answered, one text per exchange."""
    messages = [m for m in context_files.messages(conversation_id) if m["role"] in SPEAKERS]
    if live:  # the model still has what came after the last compaction
        cut = max((i for i, m in enumerate(messages) if m["role"] == "summary"), default=0)
        messages = messages[:cut]
    elif not messages:  # saved by an older Eurus, without its messages
        about = [context_files.title(conversation_id), context_files.summary(conversation_id)]
        return [(context_files.saved_at(conversation_id), "\n".join(filter(None, about)))]
    out: list[Text] = []
    last = ""
    for m in messages:
        line = f"{SPEAKERS[m['role']]}: {m['text']}"
        if not out or m["role"] == "summary" or (m["role"] == "user" and last != "user"):
            out.append((m["at"], line))
        else:
            out[-1] = (out[-1][0], f"{out[-1][1]}\n{line}")
        last = m["role"]
    return out


async def memory_search(
    index: MemoryIndex, query: str = "", since: str = "", until: str = "", conversation: str = ""
) -> str:
    if conversation:
        return _whole(conversation)
    try:
        start, end = _day(since), _day(until, end=True)
    except (ValueError, OverflowError):
        return "since and until take a date (2026-12-18) or a number of days ago (7)."
    today = f"Today is {datetime.now():%A %Y-%m-%d}."
    if not query.strip():
        found = [c for c in await index.between(start, end) if c[0] != NOTES]
        if not found:
            return f"{today} No saved conversation in that period."
        lines = [_title_line(c, at) for c, at in found[:LISTED]]
        more = f"\n({len(found) - LISTED} older ones not shown.)" if len(found) > LISTED else ""
        return _bounded(f"{today} Conversations, newest first:\n" + "\n".join(lines) + more)
    hits, meaning = await index.search(query, start, end)
    if not hits:
        return f"{today} Nothing found." + ("" if meaning else _WORDS_ONLY)
    text = f"{today} Best matches first:\n\n" + "\n\n".join(_hit_text(h) for h in hits)
    return _bounded(text + ("" if meaning else "\n\n" + _WORDS_ONLY))


_WORDS_ONLY = " (Searched by words only this time: other words may find more.)"


def _bounded(text: str) -> str:
    return offload(text, preview=TOOL_PREVIEW, limit=TOOL_LIMIT)


def _day(value: str, end: bool = False) -> float | None:
    """Midnight of a date or of N days ago; the following one with `end`, which is included."""
    value = value.strip()
    if not value:
        return None
    ago = value.isdigit() and len(value) < 8
    day = date.today() - timedelta(days=int(value)) if ago else date.fromisoformat(value)
    return datetime.combine(day + timedelta(days=end), time()).timestamp()


def _when(at: float) -> str:
    return f"{datetime.fromtimestamp(at):%a %Y-%m-%d %H:%M}"


def _title_line(conversation_id: str, at: float) -> str:
    title, summary = context_files.title(conversation_id), context_files.summary(conversation_id)
    line = f"- {_when(at)} · conversation {conversation_id} «{title}»"
    return f"{line}: {' '.join(summary.split())}" if summary else line


def _hit_text(hit: Hit) -> str:
    if hit.source == NOTES:
        return f"[{datetime.fromtimestamp(hit.at):%Y-%m-%d} · archive] {hit.text}"
    title = context_files.title(hit.source)
    return f"[{_when(hit.at)} · conversation {hit.source} «{title}»]\n{hit.text}"


def _whole(conversation_id: str) -> str:
    if conversation_id not in context_files.saved():
        return f"No saved conversation '{conversation_id}'."
    said = [
        f"{SPEAKERS[m['role']]}: {m['text']}"
        for m in context_files.messages(conversation_id)
        if m["role"] in SPEAKERS
    ]
    return _bounded("\n".join(said) or context_files.read(conversation_id))
