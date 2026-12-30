"""The live state: one query for what changes often, and its answers expire."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from livekit.agents import llm

from eurus.agent import live
from eurus.agent.agent import EurusVoiceAgent
from eurus.agent.tool_search import LISTS, STALE_LIMIT, STALE_NOTE, index_told, live_list
from eurus.agent.windows import WindowState, WindowType

SNAPSHOT = {"v": 1, "epoch": "e", "rev": 1, "active": "content-1"}
PDF = {"id": "content-1", "type": "pdf", "title": "Manual", "actions": [], "pinned": False}


def test_reads_every_part_or_only_the_one_asked_for():
    parts = {"sessions": lambda: ["- eurus · Claude: working"], "tasks": lambda: []}
    assert live.read(parts) == {"ok": True, "sessions": ["- eurus · Claude: working"]}
    assert live.read(parts, "Tasks") == {"ok": True, "nothing": "nothing in tasks"}
    assert live.read(parts, "mail") == {
        "ok": False, "code": "unknown_part", "parts": ["sessions", "tasks"],
    }  # fmt: skip
    assert live.read({})["nothing"] == "nothing open or pending"


def test_a_reader_always_tells_the_present_and_a_broken_one_hides_nothing():
    now = ["a"]

    def broken():
        raise RuntimeError("core down")

    parts = {"sessions": lambda: list(now), "flows": broken}
    assert live.read(parts) == {"ok": True, "sessions": ["a"], "flows": ["unavailable"]}
    now[:] = ["b"]
    assert live.read(parts, "sessions")["sessions"] == ["b"]


def test_window_lines_mark_the_active_one():
    windows = WindowState()
    windows.declare("d", {"pdf": WindowType("pdf", "PDF", "pdf")})
    windows.apply("d", {**SNAPSHOT, "windows": [{**PDF, "maximized": False}]})
    assert live.window_lines(windows) == ["«Manual» (pdf), active"]


def test_a_state_answer_is_a_live_list_by_part():
    assert ("state", "") in LISTS
    assert live_list("state", "{}") == ("state", "", "")
    assert live_list("state", {"part": "tasks"}) == ("state", "", "tasks")
    assert live_list("task", {"action": "add"}) is None  # the lists of before, as before
    assert live_list("task", {"action": "show", "ref": "a/b"}) == ("task", "show", "a/b")


def test_an_older_state_answer_stays_as_one_line():
    big = {"ok": True, "tasks": ["x" * STALE_LIMIT]}
    ctx = llm.ChatContext.empty()
    for call_id in ("a", "b"):
        ctx.items.append(llm.FunctionCall(call_id=call_id, name="state", arguments="{}"))
        ctx.items.append(
            llm.FunctionCallOutput(
                call_id=call_id, name="state", output=json.dumps(big), is_error=False
            )
        )
    out = {i.call_id: i.output for i in index_told(ctx).items if i.type == "function_call_output"}
    assert out["a"].startswith("Estado consultado a las ") and out["a"].endswith(STALE_NOTE)
    assert json.loads(out["b"]) == big


@pytest.mark.asyncio
async def test_the_agent_answers_state_and_always_publishes_it():
    agent = EurusVoiceAgent()
    agent.windows.declare("d", {"pdf": WindowType("pdf", "PDF", "pdf")})
    agent.windows.apply("d", {**SNAPSHOT, "windows": [{**PDF, "maximized": False}]})
    agent.live["sessions"] = lambda: ["- eurus · Claude · «PR 33»: working"]
    assert json.loads(await agent.state(None)) == {
        "ok": True,
        "windows": ["«Manual» (pdf), active"],
        "sessions": ["- eurus · Claude · «PR 33»: working"],
    }
    agent.acp = SimpleNamespace(
        live_state=lambda: "Open code-agent sessions:\n- a: idle", _listed=[]
    )
    agent.tasks = SimpleNamespace(live=lambda sessions: ["demo/x · «Probar» · analisis"])
    agent.flows = SimpleNamespace(live=lambda: [])
    del agent.live["sessions"]
    assert json.loads(await agent.state(None)) == {
        "ok": True,
        "sessions": ["Open code-agent sessions:", "- a: idle"],
        "tasks": ["demo/x · «Probar» · analisis"],
        "windows": ["«Manual» (pdf), active"],
    }
    assert json.loads(await agent.state(None, part="windows")).keys() == {"ok", "windows"}
    assert "state" in agent.search.published({"state", "web_search"}, {}, set())


def test_the_tasks_guidance_asks_the_state_before_the_list():
    from eurus.agent.guidance import TASKS_GUIDANCE

    rule = " ".join(TASKS_GUIDANCE.split())
    assert (
        'call `state` (part "tasks")' in rule and "never to find out which one needs them" in rule
    )


def test_a_change_is_told_once_and_the_first_reading_is_not_one():
    now = {"sessions": ["a"], "windows": ["w"]}
    parts = {name: (lambda name=name: list(now[name])) for name in now}
    seen: dict = {}
    assert live.changed(parts, seen) == []  # the first reading
    now["sessions"] = ["a", "b"]
    assert live.changed(parts, seen) == ["sessions"]
    assert live.changed(parts, seen) == []  # told once
    now["windows"] = []
    assert live.changed({"windows": parts["windows"]}, seen) == ["windows"]


@pytest.mark.asyncio
async def test_the_agent_tells_what_changed_in_a_few_words_never_the_state():
    agent = EurusVoiceAgent()
    lines = ["- eurus · Claude · «PR 33»: working"]
    agent.live["sessions"] = lambda: list(lines)
    assert agent.live_changes() == ""
    lines.append("- eurus · Codex · «un secreto»: idle")
    note = agent.live_changes()
    assert "sessions" in note and "`state`" in note and "secreto" not in note and len(note) < 200
    assert agent.live_changes() == ""
    lines.pop()
    await agent.state(None, part="sessions")  # it read it itself: nothing left to tell
    assert agent.live_changes() == ""


def test_the_focus_moving_is_not_a_change():
    seen: dict = {}
    lines = ["«Ajustes» (settings)", "«eurus» (acp), active"]
    parts = {"windows": lambda: list(lines)}
    assert live.changed(parts, seen) == []
    lines[:] = ["«Ajustes» (settings), active", "«eurus» (acp)"]
    assert live.changed(parts, seen) == []
    lines.pop()
    assert live.changed(parts, seen) == ["windows"]


@pytest.mark.asyncio
async def test_the_app_in_front_is_told_whole_when_it_changes_and_read_with_state():
    agent = EurusVoiceAgent()
    assert agent.live_changes() == "" and "place" not in agent._live_parts()
    agent.place = {"app": "Terminal"}
    assert agent.live_changes() == ""  # first reading: the clean session already carries it
    assert agent.live_state() == "the user has Terminal in front; looking allowed: no"
    agent.place = {"app": "DaVinci\nResolve " + "x" * 200}
    note = agent.live_changes()
    assert note.startswith("[Estado] Ahora: the user has DaVinci Resolve x")
    assert "`state`" not in note
    assert "\n" not in note and len(note) < 140
    assert agent.live_changes() == ""
    assert json.loads(await agent.state(None, part="place"))["place"][0].startswith("the user has")


def test_the_place_line_carries_the_window_title_cut_to_fit():
    place = {"app": "Code", "window": "live.py\n— eurus"}
    assert live.place_lines(place) == [
        "the user has Code in front, window «live.py — eurus»; looking allowed: no"
    ]
    content = {"level": "content", "exclude": []}
    assert live.place_lines(place, content)[0].endswith("; looking allowed: yes")
    (long,) = live.place_lines({"app": "x" * 200, "window": "t" * 300}, content)
    assert len(long) == live.PLACE_MAX and long.endswith("…»; looking allowed: yes")


def test_level_off_tells_nothing_and_a_private_app_is_told_without_name_or_title():
    place = {"app": "Signal", "window": "Chat con Ana"}
    assert live.place_lines(place, {"level": "off", "exclude": []}) == []
    (line,) = live.place_lines(place, {"level": "content", "exclude": ["signal"]})
    assert line == "the user is in a private app; looking allowed: no"
    agent = EurusVoiceAgent()
    agent.place = {"app": "Terminal"}
    assert agent.live_changes() == ""
    agent.place_options["exclude"] = ["SIGNAL"]
    agent.place = place  # the brain is told it left Terminal, never where to
    assert agent.live_changes() == f"[Estado] Ahora: {line}."
    agent.place_options["level"] = "off"
    assert agent.live_state() == "" and "place" not in agent._live_parts()


@pytest.mark.asyncio
async def test_look_at_screen_refuses_by_level_and_over_a_private_app(monkeypatch):
    from eurus.agent import agent as agent_module

    monkeypatch.setattr(agent_module, "emit", AsyncMock())
    agent = EurusVoiceAgent()
    agent.place = {"app": "Signal"}
    assert "looking is off" in await agent.look_at_screen(None)  # level `app`, nothing shared
    agent.place_options["level"] = "content"
    assert (await agent.look_at_screen(None)).startswith("screen not shared")
    agent.screen = SimpleNamespace(frame="data:image/png;base64,AAAA", width=1280)
    agent.place_options.update(level="app", exclude=["signal"])
    assert (await agent.look_at_screen(None)).startswith("private app in front")
    agent.place_options["exclude"] = []
    agent._attach = AsyncMock()  # a screen the user shared themselves: allowed at any level
    assert (await agent.look_at_screen(None)).startswith("frame attached")


@pytest.mark.asyncio
async def test_the_summary_is_counted_until_it_is_read_by_name():
    agent = EurusVoiceAgent()
    waiting = ["terminó la copia", "llegó el informe"]

    async def take():
        waiting.clear()

    agent.live["notices"], agent.live_take["notices"] = lambda: list(waiting), take
    assert agent.live_changes() == ""
    waiting.append("otro")
    assert "3 aviso(s) esperan para el resumen" in agent.live_changes()
    assert json.loads(await agent.state(None))["notices"] == [
        "3 waiting; read part notices when the moment fits"
    ]
    assert waiting  # a general reading does not hand them over
    assert len(json.loads(await agent.state(None, part="notices"))["notices"]) == 3
    assert not waiting and agent.live_changes() == ""
