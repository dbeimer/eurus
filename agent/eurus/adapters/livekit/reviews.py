from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import date, datetime, timedelta
from pathlib import Path

from livekit.agents import function_tool
from loguru import logger

from eurus.adapters.livekit.conversation_context import when
from eurus.adapters.livekit.routines import NEWS, RESUME_OFFER_SECONDS, RoutineSource
from eurus.adapters.review_file import Diary, Records, conversations
from eurus.application import reviews as R
from eurus.application.capability_index import fold
from eurus.application.files import locked, write_atomic
from eurus.application.proactive import Entry
from eurus.application.tasks import one_line, parts
from eurus.tools.recall_tool import offload

SOURCE, TOPIC = "reviews", "tu cierre"
OFFER_FOR = timedelta(hours=1)
MISSED_DAYS = 7
KEEP = 60
RESULT_LIMIT, RESULT_PREVIEW = 8000, 4000

REVIEW_TOOL = {
    "name": "goals_review",
    "description": (
        "The user's review of their day or week against their goals, kept in their notes. start "
        "writes what the records say (done, worked on, pending, what comes next) and returns it "
        "with their goals, what they answered last time and the questions left to ask; answer "
        "saves one answer. Not for reviewing code or documents."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["start", "answer"]},
            "kind": {"type": "string", "enum": [R.DAY, R.WEEK]},
            "date": {
                "type": "string",
                "description": "AAAA-MM-DD, any day of it; omit for the current one.",
            },
            "question": {"type": "string", "description": "answer: the question, word for word."},
            "text": {"type": "string", "description": "answer: what they said, in their words."},
        },
        "required": ["action", "kind"],
        "additionalProperties": False,
    },
}


class ReviewEngine:
    def __init__(
        self,
        runtime,
        projects_dir: Path,
        path: Path,
        *,
        queue,
        options: dict,
        clock: Callable[[], datetime] = datetime.now,
    ) -> None:
        self.runtime, self.path, self.queue = runtime, path, queue
        self.options, self.clock = options, clock
        self.records, self.diary = Records(projects_dir), Diary(projects_dir)
        self.tools = [function_tool(self._tool, raw_schema=REVIEW_TOOL)]
        self._failing = False
        queue.sources[SOURCE] = RoutineSource(runtime, self._heard)

    async def _tool(self, raw_arguments: dict) -> str:
        now, asked = self.clock(), raw_arguments
        question, text = one_line(asked.get("question") or ""), (asked.get("text") or "").strip()
        answering = asked.get("action") == "answer"
        try:
            kind = asked.get("kind")
            day = date.fromisoformat(asked.get("date") or R.day_of(now).isoformat())
        except ValueError:
            return _reply(False, code="invalid_value", field="date")
        if kind not in R.HEADINGS or (answering and not (question and text)):
            return _reply(False, code="invalid_value", needs=["kind", "question", "text"])
        try:
            if answering:
                return _reply(
                    True, **await asyncio.to_thread(self.answer, kind, day, question, text)
                )
            return _reply(True, **await asyncio.to_thread(self.start, kind, day))
        except (OSError, ValueError) as exc:
            logger.warning("Review not saved | {!r}", exc)
            return _reply(False, code="not_saved", reason=str(exc))

    def start(self, kind: str, day: date) -> dict:
        with self._editing() as saved:
            entry = self._write(saved, kind, day)
        facts = entry["facts"]
        result = {
            "questions": self._unanswered(kind, entry),
            "answered": entry["answers"],
            "done": list(facts["done"].values()),
            "worked": facts["worked"],
            "pending": facts["pending"],
            "ahead": facts["ahead"],
            "goals": self.records.goals(),
            "last_time": _before(saved, kind, day).get("answers", {}),
            "path": str(self.diary.path(kind, day)),
        }
        if kind == R.DAY:
            result["last_week"] = _before(saved, R.WEEK, day).get("answers", {})
            result["conversations"] = conversations(day)
        else:
            result["days"] = {str(d): self._as_the_user_left_it(d) for d in _reviewed(saved, day)}
        return result

    def answer(self, kind: str, day: date, question: str, text: str) -> dict:
        questions = self.options[f"{kind}_questions"]
        question = next((q for q in questions if _same(q, question)), question)
        with self._editing() as saved:
            entry = self._write(saved, kind, day, {question: text})
        return {"questions": self._unanswered(kind, entry)}

    def _unanswered(self, kind: str, entry: dict) -> list[str]:
        return [q for q in self.options[f"{kind}_questions"] if q not in entry["answers"]]

    def _as_the_user_left_it(self, day: date) -> str:
        return parts(self.diary.read(R.DAY, day)).get(R.HEADINGS[R.DAY], "")

    def _facts(self, saved: dict, kind: str, day: date) -> R.Facts:
        told = set(_before(saved, kind, day).get("facts", {}).get("done", {}))
        return self.records.facts(kind, day, self.clock(), told)

    def _write(self, saved: dict, kind: str, day: date, new: dict[str, str] | None = None) -> dict:
        entries = saved.setdefault(kind, {})
        entry = entries.get(R.key(kind, day)) or {"answers": {}, "written": "", "told": False}
        if new is None or "facts" not in entry:
            facts = self._facts(saved, kind, day)
            if kind == R.WEEK:
                facts.notes = [self.diary.path(R.DAY, d).stem for d in _reviewed(saved, day)]
            entry["facts"] = asdict(facts)
        entry["answers"] |= new or {}
        section = R.render(kind, R.Facts(**entry["facts"]), entry["answers"])
        added = "\n\n".join(R.render_answer(*answer) for answer in (new or {}).items())
        note = self.diary.read(kind, day)
        placed = R.place(note, kind, entry["written"], section, added)
        if placed != note:
            self.diary.write(kind, day, placed)
        if section in placed.replace("\r\n", "\n"):
            entry["written"] = section
        entries[R.key(kind, day)] = entry
        saved[kind] = dict(sorted(entries.items())[-KEEP:])
        return entry

    def _read(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}

    @contextmanager
    def _editing(self) -> Iterator[dict]:
        with locked(self.path.with_suffix(".lock")):
            saved = self._read()
            yield saved
            write_atomic(self.path, json.dumps(saved, ensure_ascii=False, indent=2))

    async def tick(self, now: datetime, starting: bool) -> None:
        try:
            if starting:
                await self._open(now)
            await self._offer(now)
            self._failing = False
        except Exception:
            if not self._failing:
                logger.exception("reviews not checked")
            self._failing = True

    async def _offer(self, now: datetime) -> None:
        at, day = self.options["day_at"], R.day_of(now)
        if not at or not R.slot(day, at) <= now < R.slot(day, at) + OFFER_FOR:
            return
        if _settled(self._read(), day):
            return
        with self._editing() as saved:
            if _settled(saved, day):
                return
            saved["offered"] = str(day)
        weekly = self.options["week_day"] == R.WEEKDAYS[day.weekday()]
        await self._say("offer", str(day), R.offer(at, weekly))

    async def _open(self, now: datetime) -> None:
        text, told = await asyncio.to_thread(self.opening, now)
        if text:
            offering = getattr(self.runtime.agent, "resume_offer", None) is not None
            hold = RESUME_OFFER_SECONDS if offering else None
            await self._say(NEWS, str(R.day_of(now)), text, told=told, hold=hold)

    async def _say(
        self, kind: str, day: str, text: str, told=(), hold: float | None = None
    ) -> None:
        data = {"name": TOPIC, "told": told}
        await self.queue.post(Entry(SOURCE, kind, (kind, day), text, data=data, hold=hold))

    def opening(self, now: datetime) -> tuple[str, list[list[str]]]:
        today = R.day_of(now)
        day = self._last_day_closing_a_missed_one(today)
        if day is None:
            return "", []
        saved = self._read()
        last = [(R.DAY, R.key(R.DAY, day)), (R.WEEK, R.key(R.WEEK, today - timedelta(days=7)))]
        reviews = {(k, key): saved.get(k, {}).get(key) for k, key in last}
        untold = {ref: entry for ref, entry in reviews.items() if entry and not entry["told"]}
        if not untold:
            return "", []
        answers = {q: text for entry in untold.values() for q, text in entry["answers"].items()}
        open_ = self.records.open_lines()
        due = [line for line, at in open_.items() if at and at <= today]
        left = [
            line
            for line in reviews[last[0]]["facts"]["pending"]
            if line in open_ and line not in due
        ]
        at_night = datetime.combine(day, datetime.max.time())
        spoken = R.opening(when(at_night.timestamp(), now), answers, left, due)
        return spoken, [list(ref) for ref in untold]

    def _last_day_closing_a_missed_one(self, today: date) -> date | None:
        saved = self._read()
        if not saved.get(R.DAY):
            return None
        for back in range(1, MISSED_DAYS + 1):
            day = today - timedelta(days=back)
            if str(day) in saved[R.DAY]:
                return day
            facts = self._facts(saved, R.DAY, day)
            if facts.done or facts.worked:
                with self._editing() as saved:
                    self._write(saved, R.DAY, day)
                return day
        return None

    def _heard(self, entry: Entry) -> None:
        with self._editing() as saved:
            for kind, key in entry.data["told"]:
                saved[kind][key]["told"] = True


def _before(saved: dict, kind: str, day: date) -> dict:
    entries = saved.get(kind, {})
    return entries.get(max((k for k in entries if k < R.key(kind, day)), default=""), {})


def _reviewed(saved: dict, day: date) -> list[date]:
    return [d for d in R.days_of(R.WEEK, day) if str(d) in saved.get(R.DAY, {})]


def _settled(saved: dict, day: date) -> bool:
    return saved.get("offered") == str(day) or str(day) in saved.get(R.DAY, {})


def _same(question: str, asked: str) -> bool:
    return fold(question).strip("¿? ") == fold(asked).strip("¿? ")


def _reply(ok: bool, **data) -> str:
    text = json.dumps({"ok": ok, **data}, ensure_ascii=False)
    return offload(text, limit=RESULT_LIMIT, preview=RESULT_PREVIEW)
