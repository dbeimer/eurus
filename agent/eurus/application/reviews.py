from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from eurus.application.tasks import one_line, section_range

DAY, WEEK = "day", "week"
DAY_STARTS = time(5)
SPOKEN_LINES = 5
HEADINGS = {DAY: "Cierre del día", WEEK: "Cierre de la semana"}
WEEKDAYS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
NO_WEEK = "ninguno"
QUESTIONS = {
    DAY: [
        "¿Qué más avanzaste hoy que no esté en la lista?",
        "¿Qué de hoy te acercó a una de tus metas?",
        "¿Cuál es tu plan para mañana?",
    ],
    WEEK: [
        "¿Cuál de tus metas avanzó esta semana y cuál se quedó quieta?",
        "¿Qué vas a dejar, delegar o hacer distinto?",
        "¿En qué te vas a enfocar la próxima semana?",
    ],
}


@dataclass
class Facts:
    done: dict[str, str] = field(default_factory=dict)
    worked: list[str] = field(default_factory=list)
    pending: list[str] = field(default_factory=list)
    ahead: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def day_of(now: datetime) -> date:
    return (now - timedelta(hours=DAY_STARTS.hour)).date()


def days_of(kind: str, day: date) -> list[date]:
    if kind == DAY:
        return [day]
    monday = day - timedelta(days=day.weekday())
    return [monday + timedelta(days=n) for n in range(7)]


def key(kind: str, day: date) -> str:
    return day.isoformat() if kind == DAY else day.strftime("%G-W%V")


def slot(day: date, at: str) -> datetime:
    clock = time.fromisoformat(at)
    return datetime.combine(day + timedelta(days=clock < DAY_STARTS), clock)


def render(kind: str, facts: Facts, answers: dict[str, str]) -> str:
    blocks = {
        "Avanzaste": list(facts.done.values()) or ["Nada registrado."],
        "Trabajaste en": facts.worked,
        "Quedó pendiente": facts.pending,
        "Para mañana" if kind == DAY else "Lo que viene": facts.ahead,
        "Notas de la semana": [f"[[{name}]]" for name in facts.notes],
    }
    listed = [
        f"### {title}\n" + "\n".join(f"- {line}" for line in lines)
        for title, lines in blocks.items()
        if lines
    ]
    answered = [render_answer(question, text) for question, text in answers.items()]
    return "\n\n".join([f"## {HEADINGS[kind]}", *listed, *answered]) + "\n"


def render_answer(question: str, text: str) -> str:
    without_headings = re.sub(r"(?m)^(\s*)#", r"\1\\#", text.strip())
    return f"### {question}\n{without_headings}"


def place(note: str, kind: str, written: str, new: str, added: str = "") -> str:
    eol = "\r\n" if "\r\n" in note else "\n"
    written, new, added = (text.replace("\n", eol) for text in (written, new, added))
    untouched = written and written in note
    if untouched:
        return note.replace(written, new, 1)
    lines = note.split("\n")
    found = section_range([line.rstrip("\r") for line in lines], HEADINGS[kind])
    if not written or found is None:
        return _append(note, new, eol)
    if not added:
        return note
    head, tail = "\n".join(lines[: found[1]]), "\n".join(lines[found[1] :])
    return _append(head, added + eol, eol) + (eol + tail if tail else "")


def _append(note: str, text: str, eol: str) -> str:
    missing = 0 if not note else 2 - note.endswith(eol) - note.endswith(eol * 2)
    return note + eol * missing + text


def offer(at: str, weekly: bool) -> str:
    what = "del cierre del día y de la semana" if weekly else "del cierre del día"
    return f"Son las {at}, la hora {what}. Pregunta si lo hacen ahora."


def opening(when: str, answers: dict[str, str], pending: list[str], due: list[str]) -> str:
    parts = [
        f"a «{question}» respondió: {one_line(text).rstrip('.')}"
        for question, text in answers.items()
    ]
    parts += [
        f"{title}: {'; '.join(_first(lines))}"
        for title, lines in (("quedó pendiente", pending), ("toca hoy", due))
        if lines
    ]
    return f"Del último cierre ({when}): {'. '.join(parts)}." if parts else ""


def _first(lines: list[str]) -> list[str]:
    more = len(lines) - SPOKEN_LINES
    return [*lines[:SPOKEN_LINES], f"y {more} más"] if more > 0 else lines
