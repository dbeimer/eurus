"""Tasks on disk: the card (`<project>/PROJECT.md`, or `general.md`), its `hechas.md` and the
folder of each task. Every change re-reads under a lock shared between processes (one Eurus per
call) and rewrites only that task's lines. Rules: application/tasks.py."""

from __future__ import annotations

import contextlib
import re
from datetime import date, datetime
from pathlib import Path

from eurus.application import tasks as T
from eurus.application.files import locked, write_atomic
from eurus.application.vault import DONE_FILE, TASKS_DIR, card_file, card_names

GENERAL = "general"
PROGRESS = "avance.md"
TURN_HEADING = re.compile(r"^## (\d{4}-\d{2}-\d{2} \d{2}:\d{2}) · .*$", re.M)


class TaskError(Exception):
    """A refused change, with its stable code."""

    def __init__(self, code: str, matches: list | None = None) -> None:
        super().__init__(code)
        self.code, self.matches = code, matches


class TaskFiles:
    def __init__(self, projects_dir: Path) -> None:
        self.root = Path(projects_dir)

    def card(self, project: str) -> Path:
        if project == GENERAL:
            return self.root / f"{GENERAL}.md"
        return card_file(self.root, self._dir(project).name)

    def done_file(self, project: str) -> Path:
        return self._dir(project) / DONE_FILE

    def folder(self, project: str, task_id: str) -> Path:
        return self._dir(project) / TASKS_DIR / task_id

    def _dir(self, project: str) -> Path:
        if project != Path(project).name or project in ("", ".", ".."):
            raise TaskError("unknown_task")
        return self.root / project

    def projects(self) -> list[str]:
        return [GENERAL, *card_names(self.root)]

    # -- reading ------------------------------------------------------------------------------

    def read(self, project: str) -> tuple[list[T.Task], list[T.Task]]:
        """`(open, done)`. An id in both (a crash while completing) counts as done."""
        done = T.read_tasks(_read(self.done_file(project)), section=None)
        text = _read(self.card(project))
        finished = {t.meta.get("id") for t in done} - {None}
        open_ = T.read_tasks(text, section=T.SECTION)
        open_ = [t for t in open_ if t.meta.get("id") not in finished]
        derived = [t for t in open_ if "id" not in t.meta]
        used = {t.id for t in done} | {t.id for t in open_ if "id" in t.meta}
        for task in derived:  # never the id of a done task
            task.id = T.unique_id(T.slug(task.title), used)
            used.add(task.id)
        return open_, done

    def turns(self, project: str, task_id: str) -> list[tuple[datetime, str]]:
        parts = TURN_HEADING.split(_read(self.folder(project, task_id) / PROGRESS))
        return [
            (datetime.fromisoformat(at), text.strip())
            for at, text in zip(parts[1::2], parts[2::2], strict=True)
        ]

    # -- writing ------------------------------------------------------------------------------

    @contextlib.contextmanager
    def locked(self, project: str):
        with locked(self._dir(project) / ".tareas.lock"):
            yield

    def add(self, project: str, title: str, **meta: str) -> T.Task:
        title = T.one_line(title)
        if not title:
            raise TaskError("invalid_value")
        if project != GENERAL and not self.card(project).exists():
            raise TaskError("unknown_project")
        with self.locked(project):
            open_, done = self.read(project)
            taken = {t.id for t in (*open_, *done)}
            task = T.Task(title, {**_clean(meta), "id": T.unique_id(T.slug(title), taken)})
            task.id = task.meta["id"]
            path = self.card(project)
            write_atomic(path, T.add_task(_read(path), task))
        return task

    def add_material(self, project: str, link: str) -> None:
        with self.locked(project):
            path, line = self.card(project), T.Task(link, marker="- ")
            write_atomic(path, T.add_task(_read(path), line, section="Materiales"))

    def update(self, project: str, task_id: str, title: str | None = None, **meta: str) -> T.Task:
        """Changes one task; `""` removes a key. Its id is written the first time."""
        with self.locked(project):
            old = self._find(project, task_id)
            new = T.Task(T.one_line(title) if title else old.title, dict(old.meta), old.marker,
                         old.more, id=old.id)  # fmt: skip
            new.meta.update(_clean(meta), id=old.id)
            new.meta = {k: v for k, v in new.meta.items() if v}
            path = self.card(project)
            write_atomic(path, T.replace_task(_read(path), old, new))
        return new

    def complete(
        self, project: str, task_id: str, today: date | None = None, discard: bool = False
    ) -> T.Task:
        """Moves it to the done file; `discard` closes it unticked, as `descartada`."""
        with self.locked(project):
            old = self._find(project, task_id)
            key, marker = ("descartada", "- [ ] ") if discard else ("hecha", "- [x] ")
            meta = {**old.meta, "id": old.id, key: (today or date.today()).isoformat()}
            done = T.Task(old.title, meta, marker, old.more, id=old.id)
            # Done file first: a failure in between leaves a duplicate that `read` resolves.
            history = self.done_file(project)
            write_atomic(history, T.add_task(_read(history), done, section=None))
            path = self.card(project)
            write_atomic(path, T.replace_task(_read(path), old, None))
        return done

    def reopen(self, project: str, task_id: str) -> T.Task:
        with self.locked(project):
            open_, done = self.read(project)
            old = next((t for t in done if t.id == task_id), None)
            if old is None:
                raise TaskError("unknown_task")
            gone = ("hecha", "descartada", "avisada")
            meta = {k: v for k, v in old.meta.items() if k not in gone}
            task = T.Task(old.title, {**meta, "id": old.id}, "- [ ] ", old.more, id=old.id)
            path = self.card(project)
            text = _read(path)
            stale = next((t for t in T.read_tasks(text) if t.meta.get("id") == task_id), None)
            write_atomic(
                path, T.replace_task(text, stale, task) if stale else T.add_task(text, task)
            )
            history = self.done_file(project)
            write_atomic(history, T.replace_task(_read(history), old, None))
        return task

    def _find(self, project: str, task_id: str) -> T.Task:
        open_, done = self.read(project)
        found = next((t for t in open_ if t.id == task_id), None)
        if found is None:
            raise TaskError("already_done" if any(t.id == task_id for t in done)
                            else "unknown_task")  # fmt: skip
        return found


def _clean(meta: dict) -> dict:
    """One-line values without the separator; `None` means "leave it"."""
    return {k: T.one_line(v).replace("·", "-") for k, v in meta.items()
            if k in T.KEYS and v is not None}  # fmt: skip


def _read(path: Path) -> str:
    try:
        with open(path, encoding="utf-8", newline="") as file:
            return file.read()
    except FileNotFoundError:
        return ""
