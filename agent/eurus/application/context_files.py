"""One small text file per conversation: a short summary and one line per important event.

`storage/conversations/<id>.md` with `# Conversación <id>`, `## Resumen` and `## Eventos`;
`last` holds the id of the last conversation written. The file is born with its first line or
summary, so an empty conversation leaves nothing. Never the transcript. See
docs/conversation-resume.md.
"""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from loguru import logger  # application layer: no adapter imports

from eurus.config.paths import project_path

DIR = project_path("storage/conversations")
MAX_BYTES = 8192
KEEP = 30
WINDOW = 20

_current: str | None = None
_held: list[str] | None = None  # lines kept in memory while a resume offer is open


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
    global _current
    _current = conversation_id or new_id()
    if conversation_id and (DIR / f"{conversation_id}.md").exists():
        _point(conversation_id)
    return _current


def current() -> str:
    return _current or start()


def hold() -> None:
    """A resume offer is open: new lines wait until the user decides which file they go to."""
    global _held
    _held = []


def release(conversation_id: str | None = None) -> None:
    """The offer closed: write to `conversation_id` (accepted) or a new one, held lines first."""
    global _held
    lines, _held = _held or [], None
    start(conversation_id)
    for line in lines:
        _append(line)


def note(text: str) -> None:
    """One event line, `HH:MM tipo: detalle`."""
    line = f"{datetime.now():%H:%M} {' '.join(text.split())}"
    if _held is not None:
        _held.append(line)
    else:
        _append(line)


def set_summary(text: str) -> None:
    _write(current(), text.strip(), _parse(read(current()))[1])


def read(conversation_id: str) -> str:
    try:
        return (DIR / f"{conversation_id}.md").read_text(encoding="utf-8")
    except OSError:
        return ""


def summary(conversation_id: str) -> str:
    return _parse(read(conversation_id))[0]


def events(conversation_id: str | None = None) -> list[str]:
    return _parse(read(conversation_id or current()))[1]


def listing() -> list[dict]:
    """Every saved conversation, newest first: `{id, at, summary, events, current}`. The
    summary is cut so the whole list fits one RPC reply."""
    out = []
    for path in DIR.glob("*.md"):
        try:
            at = path.stat().st_mtime
        except OSError:
            continue
        text, lines = _parse(read(path.stem))
        out.append(
            {
                "id": path.stem,
                "at": at,
                "summary": text[:200],
                "events": len(lines),
                "current": path.stem == _current,
            }
        )
    return sorted(out, key=lambda c: c["at"], reverse=True)


def last() -> tuple[str, float] | None:
    """The last conversation written and its modification time, if its file still exists."""
    if KEEP <= 0:
        return None
    try:
        conversation_id = (DIR / "last").read_text().strip()
        return conversation_id, (DIR / f"{conversation_id}.md").stat().st_mtime
    except OSError:
        return None


def prune() -> None:
    files = sorted(DIR.glob("*.md"), key=lambda p: p.stat().st_mtime)
    for path in files[: max(len(files) - KEEP, 0)]:
        path.unlink(missing_ok=True)


def _append(line: str) -> None:
    summary, events = _parse(read(current()))
    _write(current(), summary, [*events, line])


def _parse(text: str) -> tuple[str, list[str]]:
    head, _, tail = text.partition("\n## Eventos\n")
    summary = head.partition("\n## Resumen\n")[2].strip()
    return summary, [line for line in tail.splitlines() if line.strip()]


def _render(conversation_id: str, summary: str, events: list[str]) -> str:
    text = f"# Conversación {conversation_id}\n"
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
