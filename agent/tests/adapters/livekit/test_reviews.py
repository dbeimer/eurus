import asyncio
import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from eurus.adapters.livekit.proactive import queue_for
from eurus.adapters.livekit.reviews import ReviewEngine
from eurus.adapters.task_file import TaskFiles
from eurus.application import context_files, proactive
from eurus.config.settings import ConfigurationError, reviews_options
from tests.adapters.livekit.test_acp_rpc import make_runtime

TUESDAY = datetime(2026, 12, 29, 21, 0)
PLAN = "¿Cuál es tu plan para mañana?"


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(proactive, "GRACE", 0)


@pytest.fixture
def wired(tmp_path):
    runtime, _ = make_runtime(agent_state="listening")
    runtime.session.current_agent = runtime.agent
    root = tmp_path / "projects"
    root.mkdir()
    (root / "general.md").write_text("## Metas\nVivir de mis productos\n\n## Tareas\n")
    clock = SimpleNamespace(now=TUESDAY)
    engine = ReviewEngine(
        runtime,
        root,
        tmp_path / "reviews.json",
        queue=queue_for(runtime),
        options=reviews_options({}),
        clock=lambda: clock.now,
    )
    return SimpleNamespace(engine=engine, clock=clock, tasks=TaskFiles(root), root=root)


async def call(w, action="start", kind="day", **arguments):
    return json.loads(await w.engine._tool({"action": action, "kind": kind, **arguments}))


def note(w, name):
    return (w.root / "diario" / f"{name}.md").read_text()


async def spoken(w):
    for _ in range(20):
        await asyncio.sleep(0.01)
    generate = w.engine.runtime.session.generate_reply
    said = [c.kwargs["instructions"] for c in generate.call_args_list]
    generate.reset_mock()
    return said


def finish(w, title, day):
    task = w.tasks.add("general", title)
    w.tasks.complete("general", task.id, today=day)


@pytest.mark.asyncio
async def test_a_day_is_written_at_once_and_each_answer_as_it_comes(wired, monkeypatch):
    monkeypatch.setattr(context_files, "KEEP", 5)
    finish(wired, "Portada", TUESDAY.date())
    context_files.start("20261229-090000")
    context_files.set_title("ayúdame con el login")
    context_files.note("web · claude terminó: login listo")
    result = await call(wired)
    assert result["done"] == ["Portada"] and result["goals"] == {
        "general": "Vivir de mis productos"
    }
    assert result["conversations"][0]["agents"][0].endswith("login listo")
    assert len(result["questions"]) == 3
    assert "- Portada" in note(wired, "2026-12-29")
    result = await call(
        wired, "answer", question="cual es tu plan para mañana", text="Terminar el login"
    )
    assert PLAN not in result["questions"]
    assert f"### {PLAN}\nTerminar el login\n" in note(wired, "2026-12-29")
    assert (await call(wired))["answered"][PLAN] == "Terminar el login"
    assert note(wired, "2026-12-29").count("## Cierre del día") == 1


@pytest.mark.asyncio
async def test_the_next_review_starts_from_the_last_and_the_week_from_its_days(wired):
    await call(wired, "answer", question=PLAN, text="Terminar el login")
    path = wired.root / "diario/2026-12-29.md"
    path.write_text(path.read_text().replace("Terminar el login", "Terminar el login (a mano)"))
    wired.clock.now = datetime(2026, 12, 30, 21, 0)
    assert (await call(wired))["last_time"] == {PLAN: "Terminar el login"}
    week = await call(wired, kind="week")
    assert list(week["days"]) == ["2026-12-29", "2026-12-30"]
    assert "(a mano)" in week["days"]["2026-12-29"]
    assert "[[2026-12-29]]" in note(wired, "2026-W53")
    await call(wired, "answer", "week", question="¿Foco?", text="Ventas")
    wired.clock.now = datetime(2027, 1, 4, 21, 0)
    assert (await call(wired))["last_week"] == {"¿Foco?": "Ventas"}


@pytest.mark.asyncio
async def test_the_start_summary_goes_on_from_it_once(wired):
    late, soon = wired.tasks.add("general", "Factura", para="2026-12-29"), "2026-12-30"
    wired.tasks.add("general", "Llamar a Luis", para=soon)
    wired.tasks.add("general", "Correo", para="2026-12-28")
    await call(wired, "answer", question=PLAN, text="Terminar el login")
    wired.tasks.complete("general", late.id)
    morning = datetime(2026, 12, 30, 9, 0)
    await wired.engine.tick(TUESDAY.replace(hour=23), starting=True)
    assert await spoken(wired) == []
    await wired.engine.tick(morning, starting=True)
    [said] = await spoken(wired)
    assert "último cierre (yesterday)" in said and "Terminar el login" in said
    assert "toca hoy: Llamar a Luis; Correo" in said and "Factura" not in said
    await wired.engine.tick(morning, starting=True)
    assert await spoken(wired) == []


@pytest.mark.asyncio
async def test_a_day_that_was_never_closed_is_closed_from_the_records_once_they_use_it(wired):
    finish(wired, "Lunes", datetime(2026, 12, 28).date())
    await wired.engine.tick(TUESDAY, starting=True)
    assert not (wired.root / "diario").exists()
    await call(wired)
    finish(wired, "Miércoles", datetime(2026, 12, 30).date())
    wired.tasks.add("general", "Vencida", para="2026-12-30")
    wired.clock.now = datetime(2027, 1, 2, 9, 0)
    await wired.engine.tick(wired.clock.now, starting=True)
    assert "- Miércoles" in note(wired, "2026-12-30")
    [said] = await spoken(wired)
    assert "on Wednesday 30 December 2026" in said and "Vencida" in said


@pytest.mark.asyncio
async def test_it_is_offered_at_the_hour_unless_it_is_done(wired):
    wired.engine.options.update(day_at="21:30", week_day="martes")
    await wired.engine.tick(TUESDAY, starting=False)
    assert await spoken(wired) == []
    at = TUESDAY.replace(minute=31)
    await wired.engine.tick(at, starting=False)
    await wired.engine.tick(at, starting=False)
    [said] = await spoken(wired)
    assert "cierre del día y de la semana" in said
    wired.clock.now = datetime(2026, 12, 30, 20, 0)
    await call(wired)
    await wired.engine.tick(datetime(2026, 12, 30, 21, 31), starting=False)
    assert await spoken(wired) == []


@pytest.mark.asyncio
async def test_a_note_that_cannot_be_written_is_said(wired):
    (wired.root / "diario").write_text("un archivo")
    result = await call(wired)
    assert (result["ok"], result["code"]) == (False, "not_saved")
    assert (await call(wired, date="ayer"))["code"] == "invalid_value"
    assert (await call(wired, "answer", question="", text="x"))["code"] == "invalid_value"


def test_the_options_are_checked():
    assert reviews_options({"day_at": "21:30"})["day_at"] == "21:30"
    asked = reviews_options({"day_questions": ["¿Una,  dos?", ""]})["day_questions"]
    assert asked == ["¿Una, dos?"]
    for bad in ({"day_at": "9pm"}, {"week_day": "lun"}, {"day_questions": [1]}, {"otra": 1}):
        with pytest.raises(ConfigurationError):
            reviews_options(bad)
