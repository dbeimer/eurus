"""Tasks as text: the lines of a card's `Tareas` section, their stage, the handoff to a coding
session and the parts of a document under review. Format: docs/tasks.md.

Stdlib only; no files (adapters/task_file.py) and no LiveKit.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime

SECTION = "Tareas"
KEYS = ("tipo", "id", "sesion", "para", "avisada", "hecha", "descartada")
DUE_HOUR = 9  # a date without time is due at this local hour
_ITEM = re.compile(r"^(- \[[ xX]\] |- |\d+\. )(.*)$")
_PAIR = re.compile(r"^([a-z]+):\s*(.*)$")
_ID = re.compile(r"^[a-z0-9-]+$")


@dataclass
class Task:
    title: str  # first line without keys
    meta: dict = field(default_factory=dict)
    marker: str = "- [ ] "
    more: list = field(default_factory=list)  # indented continuation lines, as they are
    start: int = 0  # line range in the file: [start, end)
    end: int = 0
    id: str = ""  # the written one, else derived from the title

    @property
    def done(self) -> bool:
        return self.marker.lower().startswith("- [x]")

    @property
    def text(self) -> str:
        return " ".join([self.title, *(line.strip() for line in self.more)]).strip()

    def line(self) -> str:
        return format_line(self.marker, self.title, self.meta)


def split_line(body: str) -> tuple[str, dict]:
    """`Title · key: value · …`: recognised keys are taken from the end; the rest is title."""
    parts = body.split(" · ")
    meta: dict = {}
    while len(parts) > 1:
        found = _PAIR.match(parts[-1].strip())
        if not found or found[1] not in KEYS or found[1] in meta:
            break
        meta[found[1]] = found[2].strip()
        parts.pop()
    return " · ".join(parts).strip(), meta


def format_line(marker: str, title: str, meta: dict) -> str:
    pairs = [f"{k}: {meta[k]}" for k in KEYS if meta.get(k)]
    return marker + " · ".join([one_line(title), *pairs])


def one_line(text: str) -> str:
    return " ".join(str(text).split())


def plain_words(title: str) -> list[str]:
    plain = unicodedata.normalize("NFKD", title.casefold())
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    return re.findall(r"[a-z0-9]+", plain)


def slug(title: str) -> str:
    out = ""
    for word in plain_words(title):
        if out and len(out) + len(word) > 40:
            break
        out = f"{out}-{word}" if out else word[:40]
    return out or "tarea"


def unique_id(wanted: str, taken: set) -> str:
    candidate, n = wanted, 1
    while candidate in taken:
        n += 1
        candidate = f"{wanted}-{n}"
    return candidate


def similar(title: str, tasks: list[Task]) -> list[Task]:
    """The ones that read like the same task: every word of the shorter title is in the other."""
    wanted, out = _key_words(title), []
    for task in tasks:
        words = _key_words(task.title)
        shared = wanted & words
        if shared and (wanted == words or (len(shared) > 1 and shared in (wanted, words))):
            out.append(task)
    return out


def _key_words(title: str) -> set[str]:
    """Without articles and the like; a number tells apart «vídeo 3» from «vídeo 4»."""
    return {w for w in plain_words(title) if len(w) > 3 or any(c.isdigit() for c in w)}


def section_range(lines: list[str], section: str = SECTION) -> tuple[int, int] | None:
    """Lines of the section's body, without its heading."""
    start = next((i for i, x in enumerate(lines) if x.strip() == f"## {section}"), None)
    if start is None:
        return None
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    return start + 1, end


def read_tasks(text: str, taken: set | None = None, section: str | None = SECTION) -> list[Task]:
    """The tasks of a card, in order. `taken`: ids used elsewhere (the done ones). With
    `section=None` the whole file is the list (`hechas.md`)."""
    lines = text.split("\n")
    found = section_range(lines, section) if section else (0, len(lines))
    if found is None:
        return []
    tasks: list[Task] = []
    current: Task | None = None
    for i in range(*found):
        line = lines[i].rstrip("\r")
        item = _ITEM.match(line)
        if item:
            title, meta = split_line(item[2])
            current = Task(title, meta, item[1], start=i, end=i + 1)
            if title:
                tasks.append(current)
        elif current is not None and line[:1] in (" ", "\t") and line.strip():
            current.more.append(line)
            current.end = i + 1
        else:
            current = None
    used = set(taken or ())
    for task in tasks:  # written ids first: a derived one never takes theirs
        written = task.meta.get("id", "")
        if _ID.match(written) and written not in used:
            task.id = written
            used.add(written)
    for task in tasks:
        if not task.id:
            task.id = unique_id(slug(task.title), used)
            used.add(task.id)
    return tasks


def _lines(task: Task, eol: str) -> list[str]:
    return [task.line() + eol, *(x.rstrip("\r") + eol for x in task.more)]


def replace_task(text: str, old: Task, new: Task | None) -> str:
    """The file with only that task's lines changed (or removed when `new` is None)."""
    lines = text.split("\n")
    eol = "\r" if lines[old.start].endswith("\r") else ""
    lines[old.start : old.end] = _lines(new, eol) if new else []
    return "\n".join(lines)


def add_task(text: str, task: Task, section: str | None = SECTION) -> str:
    """The file with `task` after the last line of the section (created if missing)."""
    eol = "\r" if "\r\n" in text else ""
    lines = text.split("\n")
    found = section_range(lines, section) if section else (0, len(lines))
    if found is None:
        head = text if not text or text.endswith("\n") else text + eol + "\n"
        blank = f"{eol}\n" if head else ""
        body = "\n".join(_lines(task, eol))
        return f"{head}{blank}## {section}{eol}\n{body}\n"
    start, end = found
    at = end
    while at > start and not lines[at - 1].strip():
        at -= 1
    lines[at:at] = _lines(task, eol)
    out = "\n".join(lines)
    return out if out.endswith("\n") else out + "\n"


def due(value: str | None) -> datetime | None:
    """`AAAA-MM-DD[ HH:MM]` in local time; None when it is not a date."""
    value = (value or "").strip()
    for fmt, hour in (("%Y-%m-%d %H:%M", None), ("%Y-%m-%d", DUE_HOUR)):
        try:
            found = datetime.strptime(value, fmt)
        except ValueError:
            continue
        return found.replace(hour=hour) if hour is not None else found
    return None


# ── Stage ───────────────────────────────────────────────────────────────────


def stage(*, coding: bool, approved: bool, proposal: bool, question: str | None) -> str:
    """Computed from the real state, never stored. `proposal`: a code session waits for a yes."""
    if coding:
        return "codigo"
    if approved and not proposal:
        return "cierre"
    if question in ("review", "analysis"):
        return "revision"
    return "analisis"


# ── Handoff to a coding session ─────────────────────────────────────────────

REQUIRED = ("order", "objective", "validation")
_RESULT = re.compile(r"^```eurus-result[ \t]*\n(.*?)^```[ \t]*$", re.S | re.M)


def handoff_problems(data: dict) -> list[str]:
    """What keeps a handoff from opening a session; empty when it is complete."""
    missing = [k for k in REQUIRED if not str(data.get(k) or "").strip()]
    context = data.get("context_file")
    if context is not None and not isinstance(context, str):
        missing.append("context_file: one file at most")
    return missing


def handoff_message(
    data: dict, points: list[dict] | None = None, read: list[str] | None = None,
    summary: str | None = None,
) -> str:  # fmt: skip
    """What starts the code, whatever the conversation keeps. Of the checklist `points` it gets
    the ones it can mark, numbered by their place in the list; `read`, the task's documents, and
    `summary`, the one it brings up to date at the end."""

    def listed(value) -> str:
        items = value if isinstance(value, list) else [value] if value else []
        return "\n".join(f"- {one_line(x)}" for x in items) or "- (sin indicar)"

    parts = [
        "Encargo de Eurus.",
        f"## Orden\n{data['order']}",
        f"## Objetivo\n{data['objective']}",
        f"## Archivos\n{listed(data.get('files'))}",
        f"## Decisiones ya tomadas\n{listed(data.get('decisions'))}",
        f"## Cómo se valida\n{data['validation']}",
    ]
    criteria = [
        f"{n}. {p['text']}" + (f" (se comprueba con `{p['command']}`)" if p["command"] else "")
        for n, p in enumerate(points or [], 1) if not p["by_user"]
    ]  # fmt: skip
    if criteria:
        parts.append(
            "## Criterios de aceptación\n" + "\n".join(criteria) + "\n\n"
            "Al terminar cada criterio, y antes de pasar al siguiente, escribe en su propia línea "
            "`Criterio N: hecho`, con su número. Eurus lo comprueba en ese momento y el usuario lo "
            "ve. No los juntes al final, no marques uno sin haberlo hecho y no edites checklist.md."
        )
    if data.get("context_file"):
        read = list(dict.fromkeys([*(read or []), data["context_file"]]))
    if read:
        parts.append("## Contexto\nLéelos antes de empezar:\n" + "\n".join(f"- {x}" for x in read))
    if summary:
        parts.append(f"## Al terminar\nActualiza {summary} con lo que cambió y lo que falta.")
    parts.append(
        "Si el cambio crece más de lo descrito, detente y pregunta. Termina con este bloque:\n"
        '```eurus-result\n{"changed": "qué y dónde", "validated": "con qué y qué salió", '
        '"pending": "qué falta o debe probar el usuario", "deviations": ""}\n```'
    )
    return "\n\n".join(parts)


def result(message: str) -> dict:
    """What a coding session hands back; without its block, its message marked unvalidated."""
    found = _RESULT.findall(message)
    try:
        data = json.loads(found[-1]) if found else None
    except ValueError:
        data = None
    if not isinstance(data, dict) or not data.get("changed"):
        return {"changed": message.strip()[-4000:], "validated": "", "pending": "",
                "deviations": "", "unvalidated": True}  # fmt: skip
    keys = ("changed", "validated", "pending", "deviations")
    return {**{k: str(data.get(k) or "") for k in keys}, "unvalidated": not data.get("validated")}


# An agent says a criterion is done, on a line of its own; the number is its place in the list.
_MARK = re.compile(r"^[\s>*_#-]*criterio\s+(\d+)\s*:\s*hecho[\s.*_]*$", re.I)
_MARK_START = re.compile(r"^criterio\s*\d*\s*:?\s*h?e?c?h?o?[\s.*_]*$")


def mark_in(line: str) -> int | None:
    found = _MARK.match(line)
    return int(found[1]) if found else None


def may_be_mark(start: str) -> bool:
    """A line still being written that could end up being one: not to be read aloud yet."""
    start = start.strip().lstrip(">*_#- ").casefold()
    return "criterio".startswith(start) or bool(_MARK_START.match(start))


def without_marks(text: str) -> str:
    return "\n".join(x for x in text.split("\n") if mark_in(x) is None).strip()


# ── Review by parts ─────────────────────────────────────────────────────────


START = "Inicio"


def parts(text: str, spec: bool = False) -> dict[str, str]:
    """`{title: text}` of a document, whole: its `## ` sections, or each requirement of a spec,
    and in `START` what is outside them. Repeated titles are told apart with `#2`, `#3`."""
    head = "### Requirement" if spec else "## "
    stop = ("## ", "### Requirement") if spec else ("## ",)
    out: dict[str, str] = {}
    title, body, loose = None, [], []

    def close() -> None:
        if title is None:
            loose.extend(body)
        else:
            key, n = title, 1
            while key in out:
                n += 1
                key = f"{title} #{n}"
            out[key] = "\n".join(body).strip()

    fenced = False
    for line in text.splitlines():
        if line.startswith("```"):
            fenced = not fenced
        if not fenced and line.startswith(stop):
            close()
            named = line.startswith(head)
            title, body = (line.lstrip("# ").strip(), []) if named else (None, [line])
            continue
        body.append(line)
    close()
    start = "\n".join(loose).strip()
    return {START: start, **out} if start else out


def digest(text: str) -> str:
    return hashlib.sha256(text.strip().encode()).hexdigest()[:16]


def pending_parts(documents: dict[str, dict], accepted: dict) -> list[tuple[str, str]]:
    """`(file, title)` not accepted as they are now. `documents`: file → `parts()`;
    `accepted`: file → {title: digest}. Approval is exactly an empty list."""
    return [
        (name, title)
        for name, found in documents.items()
        for title, body in found.items()
        if (accepted.get(name) or {}).get(title) != digest(body)
    ]


def accept(accepted: dict, documents: dict[str, dict], name: str, title: str) -> bool:
    body = (documents.get(name) or {}).get(title)
    if body is None:
        return False
    accepted.setdefault(name, {})[title] = digest(body)
    return True


def written(text: str) -> bool:
    """Something besides headings: a template nobody filled in says nothing."""
    return any(x.strip() and not x.lstrip().startswith("#") for x in text.splitlines())


# ── What each stage took ────────────────────────────────────────────────────


def add_spent(stage: dict, spent: dict) -> None:
    """Adds a turn's `{seconds, model, tokens}` to a stage. Without `tokens`: not reported."""
    stage["seconds"] = round(stage.get("seconds", 0) + (spent.get("seconds") or 0), 1)
    if spent.get("model"):
        stage["model"] = spent["model"]
    if tokens := spent.get("tokens"):
        total = stage.setdefault("tokens", {})
        for key, value in tokens.items():
            total[key] = total.get(key, 0) + value


# ── Checklist ───────────────────────────────────────────────────────────────

CHECKLIST = "checklist.md"
_POINT = re.compile(r"^- \[([ xX])\] (.*)$")
_COMMAND = re.compile(r"^comprobar:\s*`(.+)`$")
_VALIDATED = re.compile(r"^validado:\s*(comando|juez|usuario)$")
BY_USER = "lo compruebas tú"
CLAIMED = "por validar"  # the agent says it is done; nobody has checked it


def checklist(text: str) -> list[dict]:
    """``- [ ] Punto · comprobar: `cmd` `` or `· lo compruebas tú`, then `· por validar` or
    `· validado: who`. `state`: open, claimed or validated; ticked without saying who validated
    it is only claimed."""
    out = []
    for number, line in enumerate(text.split("\n")):
        found = _POINT.match(line.rstrip("\r"))
        if not found:
            continue
        point = {"line": number, "command": None, "by_user": False, "validated": None}
        kept, claimed = [], found[1] != " "
        for part in found[2].split(" · "):
            if match := _COMMAND.match(part.strip()):
                point["command"] = match[1]
            elif match := _VALIDATED.match(part.strip()):
                point["validated"] = match[1]
            elif part.strip() == BY_USER:
                point["by_user"] = True
            elif part.strip() == CLAIMED:
                claimed = True
            else:
                kept.append(part)
        point["text"] = " · ".join(kept).strip()
        point["done"] = found[1] != " " and point["validated"] is not None
        point["state"] = "validated" if point["done"] else "claimed" if claimed else "open"
        out.append(point)
    return out


def mark_point(text: str, index: int, by: str | None, claimed: bool = False) -> str:
    """The checklist with point `index` validated by `by`; when None, open again or `claimed`."""
    point = checklist(text)[index]
    lines = text.split("\n")
    line = lines[point["line"]]
    eol = "\r" if line.endswith("\r") else ""
    parts = [
        p for p in line.rstrip("\r")[6:].split(" · ")
        if not _VALIDATED.match(p.strip()) and p.strip() != CLAIMED
    ]  # fmt: skip
    if by or claimed:
        parts.append(f"validado: {by}" if by else CLAIMED)
    lines[point["line"]] = f"- [{'x' if by else ' '}] " + " · ".join(parts) + eol
    return "\n".join(lines)


def write_checklist(criteria: list[dict], old: str = "") -> str:
    """The checklist of the criteria the user accepted; one that did not change keeps its state."""
    lines = old.split("\n")
    kept = {(p["text"], p["command"], p["by_user"]): lines[p["line"]] for p in checklist(old)}
    out = []
    for c in criteria:
        command, by_user = c.get("command"), c.get("by_user") is True
        end = f" · comprobar: `{command}`" if command else f" · {BY_USER}" if by_user else ""
        out.append(kept.get((c["text"], command, by_user), f"- [ ] {c['text']}{end}").rstrip("\r"))
    return "\n".join(out) + "\n"


def commands_in(text: str) -> list[str]:
    """The check commands a plan card shows: what the user accepts with it."""
    return re.findall(r"comprobar:\s*`([^`\n]+)`", text)
