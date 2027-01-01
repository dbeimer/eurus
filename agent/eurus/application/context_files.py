"""Every conversation on disk, so it can be listed, read in full and continued.

`storage/conversations/<id>.md`: `# Conversación <id>`, `## Título` (the user's first words),
`## Resumen` (only if it was compacted) and `## Eventos`, one line per important event.
`storage/conversations/<id>.jsonl`: its messages in full, one `{role, text, at}` per line; role
`summary` marks where it was compacted; role `tool` is one tool call, its `text` the tool's name
and `tool` its details (`id`, `name`, `args`, `status`, `output`), for the client only:
the model's history never gets it back. `last` holds the id of the last conversation written.
Both are born with the user's first words, an event or a summary: an empty conversation leaves
nothing. See docs/conversation-resume.md.
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime
from pathlib import Path

from loguru import logger  # application layer: no adapter imports

from eurus.config.paths import project_path

DIR = project_path("storage/conversations")
MAX_BYTES = 8192
KEEP = 30
ARCHIVE = "archive"
WINDOW = 20
TITLE_MAX = 80

_current: str | None = None
_title = ""  # of `_current`; waits in memory until its file is born
_held: list[str] | None = None  # lines kept in memory while a resume offer is open
_early: list[dict] = []  # messages waiting for the user's first one, or for that offer


def configure(path: str | Path, max_bytes: int, keep: int, window: int) -> None:
    global DIR, MAX_BYTES, KEEP, WINDOW
    DIR, MAX_BYTES, KEEP, WINDOW = project_path(path), max_bytes, keep, window


def new_id() -> str:
    """Start time `YYYYMMDD-HHMMSS`; `-2`, `-3`… when that second is already taken."""
    base = conversation_id = datetime.now().strftime("%Y%m%d-%H%M%S")
    n = 1
    while conversation_id == _current or (DIR / f"{conversation_id}.md").exists():
        n += 1
        conversation_id = f"{base}-{n}"
    return conversation_id


def start(conversation_id: str | None = None) -> str:
    """Write from now on to `conversation_id` (a resumed one) or to a fresh id."""
    global _current, _title, _early
    _current = conversation_id or new_id()
    _early = []
    _title = _stored_title(read(_current))
    if conversation_id and (DIR / f"{conversation_id}.md").exists():
        _point(conversation_id)
    return _current


def current() -> str:
    return _current or start()


def active() -> str | None:
    return _current


def hold() -> None:
    """A resume offer is open: new lines wait until the user decides which file they go to."""
    global _held
    _held = []


def release(conversation_id: str | None = None) -> None:
    """The offer closed: write to `conversation_id` (accepted) or a new one, held lines first."""
    global _held, _early
    lines, _held = _held or [], None
    early = _early
    start(conversation_id)
    for line in lines:
        _append(line)
    _early = early
    # Declined: the words that answered the offer are still the user's first ones.
    first = next((m["text"] for m in early if m["role"] == "user"), "")
    set_title(first)
    _flush()


def note(text: str) -> None:
    """One event line, `HH:MM tipo: detalle`."""
    line = f"{datetime.now():%H:%M} {' '.join(text.split())}"
    if _held is not None:
        _held.append(line)
    else:
        _append(line)


def message(role: str, text: str) -> None:
    """One message of the conversation, whole. Call it after `set_title`."""
    if KEEP > 0 and text.strip():
        _early.append({"role": role, "text": text, "at": round(time.time(), 3)})
        _flush()


TOOL_OUTPUT_MAX = 20_000  # chars of a tool's output kept in the conversation file


def tool(call_id: str, name: str, args, status: str, output: str):
    """One finished tool call of the conversation (shown again when it is reopened)."""
    if KEEP <= 0:
        return
    details = {"id": call_id, "name": name, "args": args, "status": status}
    details["output"] = output[:TOOL_OUTPUT_MAX]
    _early.append({"role": "tool", "text": name, "at": round(time.time(), 3), "tool": details})
    _flush()


def messages(conversation_id: str) -> list[dict]:
    """The whole conversation, oldest first; a line cut by a crash is skipped."""
    out = []
    try:
        lines = _saved(f"{conversation_id}.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            m = json.loads(line)
            item = {"role": m["role"], "text": m["text"], "at": m["at"]}
            if m["role"] == "tool":
                item["tool"] = m.get("tool") or {}
            out.append(item)
        except (ValueError, KeyError, TypeError):
            continue
    return out


def set_title(text: str) -> None:
    """The user's first words name the conversation. Ignored once it has a title, and while a
    resume offer is open (the words answer the offer)."""
    global _title
    cid, text = current(), " ".join(text.split())
    if _title or _held is not None or not text:
        return
    _title = text if len(text) <= TITLE_MAX else text[: TITLE_MAX - 1].rstrip() + "…"
    if (DIR / f"{cid}.md").exists():
        _write(cid, *_parse(read(cid)))


def set_summary(text: str) -> None:
    _write(current(), text.strip(), _parse(read(current()))[1])


def read(conversation_id: str) -> str:
    try:
        return _saved(f"{conversation_id}.md").read_text(encoding="utf-8")
    except OSError:
        return ""


def title(conversation_id: str) -> str:
    return _stored_title(read(conversation_id))


def summary(conversation_id: str) -> str:
    return _parse(read(conversation_id))[0]


def events(conversation_id: str | None = None) -> list[str]:
    return _parse(read(conversation_id or current()))[1]


def listing() -> list[dict]:
    """Every saved conversation, newest first: `{id, at, title, summary, events, current}`. `at`
    is the user's last message, so opening one (which writes its events or its summary) never
    moves it. The summary is cut so the whole list fits one RPC reply."""
    out = []
    for path in saved(archived=False).values():
        try:
            at = _user_at(path.stem) or path.stat().st_mtime
        except OSError:
            continue
        raw = read(path.stem)
        text, lines = _parse(raw)
        out.append(
            {
                "id": path.stem,
                "at": at,
                "title": _stored_title(raw),
                "summary": text[:200],
                "events": len(lines),
                "current": path.stem == _current,
            }
        )
    return sorted(out, key=lambda c: c["at"], reverse=True)


def _user_at(conversation_id: str) -> float | None:
    said = (m["at"] for m in reversed(messages(conversation_id)) if m["role"] == "user")
    return next(said, None)


def saved(*, archived: bool = True) -> dict[str, Path]:
    folders = (DIR / ARCHIVE, DIR) if archived else (DIR,)
    return {path.stem: path for folder in folders for path in folder.glob("*.md")}


def last() -> tuple[str, float] | None:
    """The last conversation written and its modification time, if its file still exists."""
    if KEEP <= 0:
        return None
    try:
        conversation_id = (DIR / "last").read_text().strip()
        return conversation_id, (DIR / f"{conversation_id}.md").stat().st_mtime
    except OSError:
        return None


def forget(conversation_id: str) -> None:
    """Deletes a saved conversation: its summary and its messages."""
    _saved(f"{conversation_id}.md").unlink(missing_ok=True)
    _saved(f"{conversation_id}.jsonl").unlink(missing_ok=True)


def prune() -> None:
    files = sorted(saved(archived=False).values(), key=lambda p: p.stat().st_mtime)
    for path in files[: max(len(files) - KEEP, 0)]:
        (DIR / ARCHIVE).mkdir(exist_ok=True)
        for file in (_log(path.stem), path):
            if file.exists():
                os.replace(file, DIR / ARCHIVE / file.name)


def _saved(name: str) -> Path:
    path, archived = DIR / name, DIR / ARCHIVE / name
    return archived if archived.exists() and not path.exists() else path


def _log(conversation_id: str) -> Path:
    return DIR / f"{conversation_id}.jsonl"


def _flush() -> None:
    """Writes the waiting messages, once the conversation is one: the user said something (a
    greeting nobody answered leaves no file) and no resume offer is open."""
    global _early
    cid = current()
    log = _log(cid)
    if _held is not None or not _early:
        return
    if not log.exists() and all(m["role"] in ("assistant", "tool") for m in _early):
        return
    waiting, _early = _early, []
    path = DIR / f"{cid}.md"
    try:
        if not path.exists():
            _write(cid, "", [])
        with log.open("a", encoding="utf-8") as f:
            f.writelines(json.dumps(m, ensure_ascii=False) + "\n" for m in waiting)
        path.touch()  # its time is the last message's
    except OSError as exc:
        logger.warning("Conversation message not saved | {}", exc)


def _append(line: str) -> None:
    summary, events = _parse(read(current()))
    _write(current(), summary, [*events, line])


def _parse(text: str) -> tuple[str, list[str]]:
    head, _, tail = text.partition("\n## Eventos\n")
    summary = head.partition("\n## Resumen\n")[2].strip()
    return summary, [line for line in tail.splitlines() if line.strip()]


def _stored_title(text: str) -> str:
    head = text.partition("\n## Eventos\n")[0].partition("\n## Resumen\n")[0]
    return head.partition("\n## Título\n")[2].strip()


def _render(conversation_id: str, summary: str, events: list[str]) -> str:
    text = f"# Conversación {conversation_id}\n"
    if _title:
        text += f"\n## Título\n{_title}\n"
    if summary:
        text += f"\n## Resumen\n{summary}\n"
    return text + "\n## Eventos\n" + "".join(f"{line}\n" for line in events)


def _write(conversation_id: str, summary: str, events: list[str]) -> None:
    """Oldest events go first when over `MAX_BYTES`; then the summary is cut at the end."""
    if KEEP <= 0:
        return
    events = list(events)
    text = _render(conversation_id, summary, events)
    while len(text.encode()) > MAX_BYTES and events:
        events.pop(0)
        text = _render(conversation_id, summary, events)
    over = len(text.encode()) - MAX_BYTES
    if over > 0:
        cut = summary.encode()[: max(len(summary.encode()) - over, 0)]
        text = _render(conversation_id, cut.decode(errors="ignore").rstrip(), events)
    path = DIR / f"{conversation_id}.md"
    try:
        born = not path.exists()
        DIR.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
        if born:
            _point(conversation_id)
            prune()
    except OSError as exc:
        logger.warning("Conversation context not saved | {}", exc)


def _point(conversation_id: str) -> None:
    tmp = DIR / "last.tmp"
    tmp.write_text(conversation_id)
    os.replace(tmp, DIR / "last")
