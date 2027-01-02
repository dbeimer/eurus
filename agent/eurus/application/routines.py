from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Callable, Collection, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any

from eurus.application.approvals import VERB_ARGUMENTS, free_arguments
from eurus.application.files import locked, write_atomic

RECONNECTION = timedelta(hours=1)
LONGEST_RUN = timedelta(minutes=6)
LONGEST_WORK = timedelta(minutes=35)
LEVELS = ("read", "ask", "auto")  # from the one that may do least
DONE_KEPT = 20
CUT = "se cortó antes de terminar"
MAX_ROUTINES, MAX_TIMES = 8, 6
MAX_NAME, MAX_INSTRUCTION = 60, 400
WEEK = 7
NO_SESSION = {"session": "", "profile": ""}  # a run starts without the session of the one before
GRANTS_VERSION = 1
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
    # What its runs did, the newest last: {"id", "at" (its run), "what", "state"}, where `state`
    # is started | done | failed | waiting (on a card) | rejected | cancelled (its
    # card closed without a yes); `card` marks the ones that waited on one.
    done: list = field(default_factory=list)
    pending: str = ""  # the run that did something and whose notice the user has not heard
    session: str = ""  # the agent's conversation of the last run, and its profile
    profile: str = ""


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
    project: str = ""  # the name of its card: it runs in that project's folder; empty, in none
    # What it may do while it runs alone: "read", or work in its project asking the user for what
    # needs it ("ask") or only in doubt ("auto").
    level: str = "read"
    # What the user's own words let it do, deduced by the engine: {"tool", "fixed", "free"}; valid
    # while `grants_for` is `grants_key`.
    grants: tuple = ()
    grants_for: str = ""

    @property
    def works(self) -> bool:
        return self.level != "read"

    @property
    def longest(self) -> timedelta:
        return LONGEST_WORK if self.works else LONGEST_RUN

    def grants_key(self) -> str:
        asked = json.dumps([GRANTS_VERSION, self.instruction, self.servers])
        return hashlib.sha256(asked.encode()).hexdigest()[:16]

    def last_slot(self, now: datetime) -> datetime | None:
        return max((slot for slot in self._slots(now, -WEEK, 0) if slot <= now), default=None)

    def next_slot(self, now: datetime) -> datetime | None:
        return min((slot for slot in self._slots(now, 0, WEEK) if slot > now), default=None)

    def due(self, run: Run, now: datetime, starting: bool) -> bool:
        started = _parsed(run.at)
        if not self.enabled or (started and timedelta(0) <= now - started < self.longest):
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
        project=str(raw.get("project") or ""),
        level=raw.get("level") or "read",
        grants=tuple(g for g in raw.get("grants") or () if isinstance(g, dict)),
        grants_for=str(raw.get("grants_for") or ""),
    )
    if routine.level not in LEVELS or (routine.works and not routine.project):
        raise InvalidRoutine("level")
    if not (routine.servers or routine.project):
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
        if isinstance(raw, dict):
            raw = {k: v for k, v in raw.items() if k not in ("grants", "grants_for")}
        routine = replace(parse(raw), saved=stamp(now))
        with self._editing() as (routines, _):
            index = next((i for i, r in enumerate(routines) if r.id == routine.id), None)
            if index is not None:  # never what a client sends: only the engine writes them
                known = routines[index]
                routine = replace(routine, grants=known.grants, grants_for=known.grants_for)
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

    def claim_due(
        self, now: datetime, starting: bool, running: Collection[str] = ()
    ) -> list[tuple[Routine, Run]]:
        """`running`: the ones still at it here, however long they take (waiting for the user)."""

        def due_in(routines: list, runs: dict) -> list:
            return [d for d in _due(routines, runs, now, starting) if d[0].id not in running]

        if not due_in(*self._read()):
            return []
        with self._editing() as (routines, runs):
            due = due_in(routines, runs)
            runs.update({r.id: replace(run, at=stamp(now), **NO_SESSION) for r, run in due})
        return due

    def grant(self, routine: Routine, grants: list[dict]) -> None:
        key = routine.grants_key()
        with self._editing() as (routines, _):
            for i, known in enumerate(routines):
                if known.id == routine.id and known.grants_key() == key:
                    routines[i] = replace(known, grants=tuple(grants), grants_for=key)

    def note(self, routine_id: str, action: dict) -> None:
        """An action of a run, before it happens and again with how it ended. A run that acted
        counts as checked: starting Eurus again never repeats it."""
        with self._editing() as (routines, runs):
            run = runs.get(routine_id, Run())
            if all(r.id != routine_id for r in routines):
                return
            done = [dict(action) if d["id"] == action["id"] else d for d in run.done]
            if all(d["id"] != action["id"] for d in run.done):
                done = [*done, dict(action)][-DONE_KEPT:]
                at = action["at"]
                checked = max(run.checked, at)
                run = replace(run, checked=checked, pending=at, status="error", text=CUT)
            runs[routine_id] = replace(run, done=done)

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


def grants_from(answer: str, instruction: str, known: set[str]) -> list[dict]:
    """What the model deduced, held to what the text really says: a tool that exists, a fixed
    value written in it, and content that never says where it goes. ValueError if unreadable."""
    start, end = answer.find("["), answer.rfind("]")
    asked = json.loads(answer[start : end + 1]) if start >= 0 else None
    if not isinstance(asked, list):
        raise ValueError("not a list")
    grants = []
    for g in asked:
        if not isinstance(g, dict) or not isinstance(g.get("tool"), str):
            raise ValueError("not a grant")
        fixed, free = g.get("fixed") or {}, g.get("free") or []
        if not isinstance(fixed, dict) or not isinstance(free, list):
            raise ValueError("not a grant")
        if g["tool"] not in known:
            continue
        fixed = {k: v for k, v in fixed.items() if k in VERB_ARGUMENTS or _written(v, instruction)}
        free = [n for n in free_arguments([str(n) for n in free]) if n not in fixed]
        grants.append({"tool": g["tool"], "fixed": fixed, "free": free})
    return grants


def _written(value: Any, text: str) -> bool:
    if isinstance(value, list):
        return bool(value) and all(_written(v, text) for v in value)
    if isinstance(value, (dict, bool)) or not str(value or "").strip():
        return False
    word = re.escape(str(value).strip().casefold())
    return re.search(rf"(?<!\w){word}(?!\w)", text.casefold()) is not None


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
