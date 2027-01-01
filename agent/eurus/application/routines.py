from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any

from eurus.application.files import locked, write_atomic

RECONNECTION = timedelta(hours=1)
LONGEST_RUN = timedelta(minutes=5)
MAX_ROUTINES, MAX_TIMES = 8, 6
MAX_NAME, MAX_INSTRUCTION = 60, 400
WEEK = 7
CLOCK_TIME = re.compile(r"([01]\d|2[0-3]):[0-5]\d")


class InvalidRoutine(ValueError):
    def __init__(self, field: str) -> None:
        super().__init__(field)
        self.field = field


@dataclass(frozen=True)
class Run:
    at: str = ""
    checked: str = ""
    status: str = ""
    text: str = ""
    told: str = ""
    told_at: str = ""


@dataclass(frozen=True)
class Routine:
    id: str
    name: str
    instruction: str
    servers: tuple[str, ...]
    on_start: bool = False
    at: tuple[str, ...] = ()
    days: tuple[int, ...] = ()
    enabled: bool = True
    saved: str = ""

    def last_slot(self, now: datetime) -> datetime | None:
        return max((slot for slot in self._slots(now, -WEEK, 0) if slot <= now), default=None)

    def next_slot(self, now: datetime) -> datetime | None:
        return min((slot for slot in self._slots(now, 0, WEEK) if slot > now), default=None)

    def due(self, run: Run, now: datetime, starting: bool) -> bool:
        started = _parsed(run.at)
        if not self.enabled or (started and timedelta(0) <= now - started < LONGEST_RUN):
            return False
        return (starting and self._due_on_start(run, now)) or self._slot_pending(started, now)

    def _due_on_start(self, run: Run, now: datetime) -> bool:
        checked = _parsed(run.checked)
        return self.on_start and (checked is None or now - checked >= RECONNECTION)

    def _slot_pending(self, started: datetime | None, now: datetime) -> bool:
        slot = self.last_slot(now)
        since = max(filter(None, (started, _parsed(self.saved))), default=datetime.min)
        return slot is not None and slot > since

    def _slots(self, now: datetime, first: int, last: int) -> Iterator[datetime]:
        for offset in range(first, last + 1):
            day = now.date() + timedelta(days=offset)
            if not self.days or day.weekday() in self.days:
                yield from (datetime.combine(day, time.fromisoformat(at)) for at in self.at)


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
    if not isinstance(raw, dict):
        raise InvalidRoutine("routine")
    routine = Routine(
        id=str(raw.get("id") or uuid.uuid4().hex[:8]),
        name=_text(raw, "name", MAX_NAME),
        instruction=_text(raw, "instruction", MAX_INSTRUCTION),
        servers=_unique(raw, "servers", lambda v: isinstance(v, str) and bool(v)),
        on_start=_flag(raw, "on_start", False),
        at=_unique(raw, "at", lambda v: isinstance(v, str) and bool(CLOCK_TIME.fullmatch(v))),
        days=_unique(raw, "days", lambda v: type(v) is int and 0 <= v < WEEK),
        enabled=_flag(raw, "enabled", True),
        saved=str(raw.get("saved") or ""),
    )
    if not routine.servers:
        raise InvalidRoutine("servers")
    if not (routine.on_start or routine.at) or len(routine.at) > MAX_TIMES:
        raise InvalidRoutine("at")
    return routine


class RoutineStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def routines(self) -> list[Routine]:
        return self._read()[0]

    def run(self, routine_id: str) -> Run:
        return self._read()[1].get(routine_id, Run())

    def save(self, raw: Any, now: datetime) -> Routine:
        routine = replace(parse(raw), saved=stamp(now))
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

    def claim_due(self, now: datetime, starting: bool) -> list[tuple[Routine, Run]]:
        if not _due(*self._read(), now, starting):
            return []
        with self._editing() as (routines, runs):
            due = _due(routines, runs, now, starting)
            runs.update({routine.id: replace(run, at=stamp(now)) for routine, run in due})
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
        runs = {routine_id: Run(**run) for routine_id, run in data["runs"].items()}
        return [parse(raw) for raw in data["routines"]], runs

    @contextmanager
    def _editing(self) -> Iterator[tuple[list[Routine], dict[str, Run]]]:
        with locked(self.path.with_suffix(".lock")):
            routines, runs = self._read()
            yield routines, runs
            data = {
                "routines": [asdict(routine) for routine in routines],
                "runs": {routine_id: asdict(run) for routine_id, run in runs.items()},
            }
            write_atomic(self.path, json.dumps(data, ensure_ascii=False, indent=2))


def stamp(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def _due(
    routines: list[Routine], runs: dict[str, Run], now: datetime, starting: bool
) -> list[tuple[Routine, Run]]:
    pairs = [(routine, runs.get(routine.id, Run())) for routine in routines]
    return [(routine, run) for routine, run in pairs if routine.due(run, now, starting)]


def _parsed(moment: str) -> datetime | None:
    return datetime.fromisoformat(moment) if moment else None


def _text(raw: dict, field: str, limit: int) -> str:
    value = raw.get(field)
    if not isinstance(value, str) or not 0 < len(value.strip()) <= limit:
        raise InvalidRoutine(field)
    return value.strip()


def _flag(raw: dict, field: str, default: bool) -> bool:
    value = raw.get(field, default)
    if type(value) is not bool:
        raise InvalidRoutine(field)
    return value


def _unique(raw: dict, field: str, valid: Callable[[Any], bool]) -> tuple:
    value = raw.get(field) or []
    if not isinstance(value, (list, tuple)) or not all(valid(v) for v in value):
        raise InvalidRoutine(field)
    return tuple(sorted(set(value)))
