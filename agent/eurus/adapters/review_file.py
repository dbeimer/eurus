from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from pathlib import Path

from eurus.adapters.task_file import GENERAL, TaskFiles, _read
from eurus.application import context_files
from eurus.application import reviews as R
from eurus.application import tasks as T
from eurus.application.files import write_atomic
from eurus.application.vault import obsidian_settings, vault_of
from eurus.tools.projects_tool import iter_cards, load_general

DIARY = "diario"
NEXT_ACTIONS = 5
LOOK_BACK = 60


class Records:
    def __init__(self, projects_dir: Path) -> None:
        self.root, self.tasks = projects_dir, TaskFiles(projects_dir)

    def facts(self, kind: str, day: date, now: datetime, told: set[str]) -> R.Facts:
        days = R.days_of(kind, day)
        first, last = days[0], days[-1]
        closed_until = now.date() if R.day_of(now) <= last else last
        ahead_until = last + timedelta(days=len(days))
        found, dated, next_actions = R.Facts(), [], []
        active = {card.name for card in self._active_cards()}
        for project in self.tasks.projects():
            open_, done = self.tasks.read(project)
            for task in done:
                ref, closed = f"{project}/{task.id}", task.meta.get("hecha", "")
                if first.isoformat() <= closed <= closed_until.isoformat() and ref not in told:
                    found.done[ref] = _line(project, task)
            for position, task in enumerate(open_):
                line, due = _line(project, task), _due_day(task)
                said = [
                    text for at, text in self.tasks.turns(project, task.id) if R.day_of(at) in days
                ]
                if said:
                    found.worked.append(f"{line}: {said[-1].splitlines()[0]}")
                if said or (due and due <= last):
                    found.pending.append(line)
                elif due and due <= ahead_until:
                    dated.append((task.meta["para"], line))
                elif position == 0 and project in active:
                    next_actions.append(line)
        found.ahead = [f"{line} · {at}" for at, line in sorted(dated)]
        found.ahead += next_actions[:NEXT_ACTIONS]
        return found

    def open_lines(self) -> dict[str, date | None]:
        return {
            _line(project, task): _due_day(task)
            for project in self.tasks.projects()
            for task in self.tasks.read(project)[0]
        }

    def goals(self) -> dict[str, str]:
        found = {GENERAL: load_general(self.root).get("Metas")}
        found |= {card.name: card.sections.get("Metas") for card in self._active_cards()}
        return {name: goals for name, goals in found.items() if goals}

    def _active_cards(self) -> list:
        return [card for card in iter_cards(self.root) if card.meta["estado"] == "activo"]


def _line(project: str, task: T.Task) -> str:
    return task.title if project == GENERAL else f"{task.title} ({project})"


def _due_day(task: T.Task) -> date | None:
    due = T.due(task.meta.get("para"))
    return due.date() if due else None


def conversations(day: date) -> list[dict]:
    return [
        {
            "title": saved["title"],
            "summary": saved["summary"],
            "agents": [x for x in context_files.events(saved["id"]) if " terminó: " in x],
        }
        for saved in reversed(context_files.listing())
        if R.day_of(datetime.strptime(saved["id"][:15], "%Y%m%d-%H%M%S")) == day
    ]


class Diary:
    def __init__(self, projects_dir: Path) -> None:
        self.vault = vault_of(projects_dir)
        self.root = self.vault or projects_dir / DIARY

    def path(self, kind: str, day: date) -> Path:
        options = self._options(kind)
        folder = self.root / str(options.get("folder") or "").strip("/")
        pattern = options.get("format") or ("YYYY-MM-DD" if kind == R.DAY else "GGGG-[W]WW")

        def note(back: int, language: str) -> Path:
            return folder / f"{moment_js(pattern, day - timedelta(days=back), language)}.md"

        used = (
            language
            for back in range(LOOK_BACK)
            for language in LANGUAGES
            if note(back, language).exists()
        )
        return note(0, next(used, "es"))

    def read(self, kind: str, day: date) -> str:
        path = self.path(kind, day)
        return _read(path) if path.exists() else self._from_template(kind, day, path.stem)

    def write(self, kind: str, day: date, text: str) -> None:
        linked_file = self.path(kind, day).resolve()
        write_atomic(linked_file, text)

    def _from_template(self, kind: str, day: date, title: str) -> str:
        name = str(self._options(kind).get("template") or "").removesuffix(".md")
        template = _read(self.vault / f"{name}.md") if self.vault and name else ""
        needs_templater = "<%" in template
        return "" if needs_templater else _fill(template, day, title)

    def _options(self, kind: str) -> dict:
        if self.vault is None:
            return {}
        periodic = obsidian_settings(self.vault, "plugins/periodic-notes/data.json")
        chosen = periodic.get("daily" if kind == R.DAY else "weekly") or {}
        if chosen.get("enabled"):
            return chosen
        daily = obsidian_settings(self.vault, "daily-notes.json")
        return daily if kind == R.DAY else {"folder": daily.get("folder")}


def _fill(template: str, day: date, title: str) -> str:
    defaults = {"date": "YYYY-MM-DD", "time": "HH:mm"}

    def value(found: re.Match) -> str:
        name, pattern = found.groups()
        return title if name == "title" else moment_js(pattern or defaults[name], day)

    return re.sub(r"\{\{\s*(date|time|title)\s*(?::([^}]*))?\}\}", value, template)


LANGUAGES = {
    "es": (
        "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre "
        "diciembre".split(),
        R.WEEKDAYS,
    ),
    "en": (
        "January February March April May June July August September October November "
        "December".split(),
        "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split(),
    ),
}


def moment_js(pattern: str, day: date, language: str = "es") -> str:
    months, weekdays = LANGUAGES[language]
    month, weekday, now = months[day.month - 1], weekdays[day.weekday()], datetime.now()
    year, week, _ = day.isocalendar()
    values = {
        "YYYY": f"{day:%Y}", "YY": f"{day:%y}", "Q": f"{(day.month + 2) // 3}",
        "MMMM": month, "MMM": month[:3], "MM": f"{day:%m}", "M": f"{day.month}",
        "DDDD": f"{day:%j}", "DD": f"{day:%d}", "D": f"{day.day}",
        "dddd": weekday, "ddd": weekday[:3],
        "GGGG": f"{year}", "gggg": f"{year}", "WW": f"{week:02}", "ww": f"{week:02}",
        "W": f"{week}", "w": f"{week}", "HH": f"{now:%H}", "mm": f"{now:%M}",
    }  # fmt: skip
    literal_or_token = r"\[([^\]]*)\]|" + "|".join(sorted(values, key=len, reverse=True))
    return re.sub(literal_or_token, lambda m: values.get(m[0], m[1]), pattern)
