"""Routines the user sets up: what Eurus checks on its own when it starts and at set times
(docs/routines.md).

One file keeps the routines and what came of each one's last run. Every Eurus session is its own
process, so runs are claimed under the file's lock: two open sessions never do the same one.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any

START_GAP = timedelta(hours=1)  # a session opened again this soon is not a new start
CLAIM_GAP = timedelta(minutes=5)  # longer than a run: another session is doing it now
MAX_ROUTINES = 8
MAX_TIMES = 6
MAX_NAME, MAX_INSTRUCTION = 60, 400
_TIME = re.compile(r"([01]\d|2[0-3]):[0-5]\d")


class InvalidRoutine(ValueError):
    """`str()` is the field that does not hold."""


@dataclass(frozen=True)
class Routine:
    id: str
    name: str
    instruction: str
    servers: tuple[str, ...]  # the MCP servers it may read
    on_start: bool = False
    at: tuple[str, ...] = ()  # HH:MM, local time
    days: tuple[int, ...] = ()  # 0 = Monday; empty = every day
    enabled: bool = True
    saved: str = ""  # a time that had already passed when it was saved is not a missed one

    def last_slot(self, now: datetime) -> datetime | None:
        """The latest of its times at or before `now`."""
        slots = [
            slot
            for back in range(8)
            if not self.days or (now - timedelta(days=back)).weekday() in self.days
            for at in self.at
            if (slot := _on(now - timedelta(days=back), at)) <= now
        ]
        return max(slots, default=None)

    def next_slot(self, now: datetime) -> datetime | None:
        slots = [
            slot
            for ahead in range(8)
            if not self.days or (now + timedelta(days=ahead)).weekday() in self.days
            for at in self.at
            if (slot := _on(now + timedelta(days=ahead), at)) > now
        ]
        return min(slots, default=None)

    def due(self, run: Run, now: datetime, starting: bool) -> bool:
        """A time missed while Eurus was closed stays due, so it joins the start summary."""
        if not self.enabled:
            return False
        tried = _when(run.at)
        if tried and timedelta(0) <= now - tried < CLAIM_GAP:
            return False
        if starting and self.on_start:
            checked = _when(run.checked)
            if checked is None or now - checked >= START_GAP:
                return True
        slot = self.last_slot(now)
        since = max(filter(None, (tried, _when(self.saved))), default=None)
        return slot is not None and (since is None or slot > since)


@dataclass(frozen=True)
class Run:
    at: str = ""  # when it last started
    checked: str = ""  # up to when the user knows: it found nothing, or they heard what it found
    status: str = ""  # quiet | told | error
    text: str = ""  # what it found, or why it failed
    told: str = ""  # the last thing the user heard from it
    told_at: str = ""


EXAMPLE = Routine(
    id="github",
    name="GitHub",
    instruction=(
        "Revisa mis pull requests abiertos y los que esperan mi revisión. Avísame de checks que "
        "fallan, cambios pedidos, comentarios nuevos y revisiones que me pidieron."
    ),
    servers=("github",),
    on_start=True,
    enabled=False,
)


def parse(raw: Any) -> Routine:
    """A routine from the client or the file; `InvalidRoutine` names the field that is wrong."""
    if not isinstance(raw, dict):
        raise InvalidRoutine("routine")
    name, instruction = _text(raw, "name", MAX_NAME), _text(raw, "instruction", MAX_INSTRUCTION)
    servers = _items(raw, "servers", lambda v: isinstance(v, str) and bool(v))
    at = _items(raw, "at", lambda v: isinstance(v, str) and bool(_TIME.fullmatch(v)))
    days = _items(raw, "days", lambda v: type(v) is int and 0 <= v <= 6)
    on_start, enabled = raw.get("on_start", False), raw.get("enabled", True)
    if not servers:
        raise InvalidRoutine("servers")
    if type(on_start) is not bool or type(enabled) is not bool:
        raise InvalidRoutine("routine")
    if not (on_start or at) or len(at) > MAX_TIMES:
        raise InvalidRoutine("at")
    return Routine(
        id=str(raw.get("id") or uuid.uuid4().hex[:8]),
        name=name,
        instruction=instruction,
        servers=servers,
        on_start=on_start,
        at=at,
        days=days,
        enabled=enabled,
        saved=str(raw.get("saved") or ""),
    )


class RoutineStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def routines(self) -> list[Routine]:
        return self._read()[0]

    def run(self, routine_id: str) -> Run:
        return self._read()[1].get(routine_id, Run())

    def save(self, raw: Any, now: datetime) -> Routine:
        routine = replace(parse(raw), saved=_stamp(now))
        with self._editing() as (routines, _):
            index = next((i for i, r in enumerate(routines) if r.id == routine.id), None)
            if index is not None:
                routines[index] = routine
            elif len(routines) >= MAX_ROUTINES:
                raise InvalidRoutine("limit")
            else:
                routines.append(routine)
        return routine

    def delete(self, routine_id: str) -> None:
        with self._editing() as (routines, runs):
            routines[:] = [r for r in routines if r.id != routine_id]
            runs.pop(routine_id, None)

    def claim(self, now: datetime, starting: bool) -> list[tuple[Routine, Run]]:
        """The routines to run now, each with its previous run; nobody else gets them."""
        routines, runs = self._read()
        if not any(r.due(runs.get(r.id, Run()), now, starting) for r in routines):
            return []
        with self._editing() as (routines, runs):
            due = [
                (r, runs.get(r.id, Run()))
                for r in routines
                if r.due(runs.get(r.id, Run()), now, starting)
            ]
            for routine, run in due:
                runs[routine.id] = replace(run, at=_stamp(now))
        return due

    def update(self, routine_id: str, **changes: str) -> None:
        with self._editing() as (routines, runs):
            if any(r.id == routine_id for r in routines):
                runs[routine_id] = replace(runs.get(routine_id, Run()), **changes)

    def _read(self) -> tuple[list[Routine], dict[str, Run]]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return [EXAMPLE], {}
        return [parse(r) for r in data["routines"]], {
            key: Run(**run) for key, run in data["runs"].items()
        }

    @contextmanager
    def _editing(self) -> Iterator[tuple[list[Routine], dict[str, Run]]]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            routines, runs = self._read()
            yield routines, runs
            data = {
                "routines": [asdict(r) for r in routines],
                "runs": {key: asdict(run) for key, run in runs.items()},
            }
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)


def _on(day: datetime, at: str) -> datetime:
    return datetime.combine(day.date(), time.fromisoformat(at))


def _when(stamp: str) -> datetime | None:
    return datetime.fromisoformat(stamp) if stamp else None


def _stamp(now: datetime) -> str:
    return now.isoformat(timespec="seconds")


def _text(raw: dict, field: str, limit: int) -> str:
    value = raw.get(field)
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise InvalidRoutine(field)
    return value.strip()


def _items(raw: dict, field: str, valid) -> tuple:
    value = raw.get(field) or []
    if not isinstance(value, (list, tuple)) or not all(valid(v) for v in value):
        raise InvalidRoutine(field)
    return tuple(sorted(set(value)))
