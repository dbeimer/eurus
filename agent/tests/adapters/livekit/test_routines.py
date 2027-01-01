import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from livekit.agents import function_tool, llm
from livekit.agents.llm import ToolError

from eurus.adapters.livekit import routines as module
from eurus.adapters.livekit.proactive import queue_for
from eurus.adapters.livekit.routines import NO_NEWS, RoutineEngine
from eurus.application import proactive
from eurus.application.routines import (
    MAX_INSTRUCTION,
    MAX_NAME,
    MAX_ROUTINES,
    RoutineStore,
)
from tests.adapters.livekit.test_acp_rpc import make_runtime

NOW = datetime(2026, 12, 28, 10, 0)


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(proactive, "GRACE", 0)
    monkeypatch.setattr(module, "RETRY_SECONDS", 0)


class FakeMCP:
    direct = None

    def __init__(self, status="ready", reads=("search",), writes=("merge",), server="github"):
        self.status, self.configs = {server: status}, {server: SimpleNamespace(id=server)}
        self.read_only = {f"mcp_{server}_{name}" for name in reads}
        self.call = AsyncMock(return_value="PR 5 failing")
        self.add_server = AsyncMock(side_effect=lambda config: self.status[server])
        names = (*reads, *writes) if status == "ready" else ()
        self.tools = [self._tool(server, name) for name in names]

    def _tool(self, server, name):
        async def invoke(raw_arguments: dict):
            return await self.call(name)

        schema = {"name": f"mcp_{server}_{name}", "description": "", "parameters": {}}
        tool = function_tool(invoke, raw_schema=schema)
        tool.mcp_server = server
        return tool


class Model:
    def __init__(self, *steps):
        self.steps, self.contexts, self.tools = list(steps), [], None

    async def __call__(self, model, ctx, tools):
        self.contexts.append(ctx.copy())
        self.tools = [t.id for t in tools]
        step = self.steps.pop(0)
        return (step, []) if isinstance(step, str) else ("", step)


def call(name="mcp_github_search", arguments="{}"):
    return SimpleNamespace(call_id="c", name=name, arguments=arguments)


def wired(tmp_path, chat, mcp=None, agent_state="listening", **changes):
    runtime, callbacks = make_runtime(agent_state=agent_state)
    runtime.mcp = mcp or FakeMCP()
    runtime.session.llm = Mock(spec=llm.LLM)
    runtime.session.current_agent = runtime.agent
    runtime._spawn = asyncio.ensure_future
    store = RoutineStore(tmp_path / "routines.json")
    clock = SimpleNamespace(now=NOW)
    engine = RoutineEngine(
        runtime,
        store,
        queue=queue_for(runtime),
        options={"model": ""},
        pipeline={"llm_provider": "anthropic"},
        chat=chat,
        clock=lambda: clock.now,
    )
    raw = {"name": "PRs", "instruction": "Revisa mis PRs", "servers": ["github"], "on_start": True}
    routine = store.save({**raw, **changes}, NOW)
    return engine, routine, clock


async def spoken(engine):
    for _ in range(20):
        await asyncio.sleep(0.01)
    generate = engine.runtime.session.generate_reply
    return [c.kwargs["instructions"] for c in generate.call_args_list]


@pytest.mark.asyncio
async def test_what_matters_is_said_and_only_then_counts_as_checked(tmp_path):
    chat = Model([call()], "El PR del login tiene un check fallando.")
    engine, routine, _ = wired(tmp_path, chat, agent_state="speaking")
    await engine.run_due(NOW, starting=True)
    run = engine.store.run(routine.id)
    assert run.status == "told" and run.checked == ""
    engine.runtime.session.agent_state = "listening"
    engine.queue.on_listening()
    [instructions] = await spoken(engine)
    assert "[notification] sobre «PRs»: El PR del login tiene un check fallando." in instructions
    run = engine.store.run(routine.id)
    assert run.checked == NOW.isoformat() and run.told.startswith("El PR del login")


@pytest.mark.asyncio
async def test_nothing_that_matters_is_silence(tmp_path):
    engine, routine, _ = wired(tmp_path, Model([call()], f"{NO_NEWS}.\n\nTodo en orden"))
    await engine.run_due(NOW, starting=True)
    assert await spoken(engine) == []
    run = engine.store.run(routine.id)
    assert (run.status, run.checked) == ("quiet", NOW.isoformat())


@pytest.mark.asyncio
async def test_a_finding_that_starts_like_the_silent_word_is_still_said(tmp_path):
    chat = Model([call()], "Nothing merged yet, but the login PR has a failing check.")
    engine, _, _ = wired(tmp_path, chat)
    await engine.run_due(NOW, starting=True)
    assert len(await spoken(engine)) == 1


@pytest.mark.asyncio
async def test_the_model_only_gets_and_only_reaches_tools_that_read(tmp_path):
    chat = Model([call("mcp_github_merge")], [call()], NO_NEWS)
    engine, _, _ = wired(tmp_path, chat)
    await engine.run_due(NOW, starting=True)
    assert chat.tools == ["mcp_github_search", "recall"]
    assert [c.args[0] for c in engine.runtime.mcp.call.call_args_list] == ["search"]
    assert chat.contexts[1].items[-1].is_error


@pytest.mark.asyncio
async def test_a_server_that_marks_no_tool_as_read_only_is_not_used(tmp_path):
    chat = Model()
    engine, routine, _ = wired(tmp_path, chat, mcp=FakeMCP(reads=()))
    await engine.run_due(NOW, starting=True)
    assert chat.contexts == [] and not engine.runtime.mcp.call.called
    assert "solo leen" in engine.store.run(routine.id).text


@pytest.mark.asyncio
async def test_a_check_that_could_not_be_done_is_told_once_never_passed_as_silence(tmp_path):
    chat = Model(*([call()], NO_NEWS) * 4)
    engine, routine, clock = wired(tmp_path, chat)
    engine.runtime.mcp.call.side_effect = ToolError("bad token")
    await engine.run_due(NOW, starting=True)
    assert "No se pudo revisar: no pude leer github" in (await spoken(engine))[0]
    tried_twice = len(chat.contexts) == 2 * 2
    assert tried_twice
    clock.now += timedelta(hours=8)
    await engine.run_due(clock.now, starting=True)
    assert len(await spoken(engine)) == 1
    run = engine.store.run(routine.id)
    assert (run.status, run.checked) == ("error", "")


@pytest.mark.asyncio
async def test_a_model_that_did_not_look_did_not_check(tmp_path):
    engine, routine, _ = wired(tmp_path, Model(NO_NEWS, NO_NEWS))
    await engine.run_due(NOW, starting=True)
    assert engine.store.run(routine.id).status == "error"


@pytest.mark.asyncio
async def test_a_server_down_at_startup_is_connected_again(tmp_path):
    mcp = FakeMCP(status="unavailable")
    up = FakeMCP()

    async def connect(config):
        mcp.tools, mcp.status = up.tools, up.status
        return "ready"

    mcp.add_server = AsyncMock(side_effect=connect)
    engine, routine, _ = wired(tmp_path, Model([call()], NO_NEWS), mcp=mcp)
    await engine.run_due(NOW, starting=True)
    assert engine.store.run(routine.id).status == "quiet"
    engine.runtime.agent.rebuild.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_new_conversation_in_the_middle_does_not_stop_the_routines(tmp_path):
    engine, routine, _ = wired(tmp_path, Model([call()], [call()], NO_NEWS))
    engine.runtime.mcp.call.side_effect = [asyncio.CancelledError(), "ok"]
    await engine.run_due(NOW, starting=True)
    assert engine.store.run(routine.id).status == "quiet"


@pytest.mark.asyncio
async def test_several_at_startup_are_one_intervention_and_wait_for_the_resume_offer(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(module, "RESUME_OFFER_SECONDS", 0.1)
    chat = Model([call()], [call()], "Uno.", "Dos.")
    engine, _, _ = wired(tmp_path, chat)
    raw = {"name": "Otra", "instruction": "x", "servers": ["github"], "on_start": True}
    engine.store.save(raw, NOW)
    engine.runtime.agent.resume_offer = object()
    await engine.run_due(NOW, starting=True)
    assert all(entry.hold == 0.1 for entry in engine.queue.entries)
    [instructions] = await spoken(engine)
    assert instructions.startswith("2 new notice(s)")


@pytest.mark.asyncio
async def test_an_acp_brain_needs_a_model_of_its_own(tmp_path):
    engine, routine, _ = wired(tmp_path, Model([call()], NO_NEWS))
    engine.pipeline = {"llm_provider": "acp"}
    await engine.run_due(NOW, starting=True)
    assert "elegir su modelo" in engine.store.run(routine.id).text
    engine.options["model"] = "openrouter/anthropic/claude-haiku-5.5"
    engine._llm_for = AsyncMock()
    await engine.run_now(routine)
    engine._llm_for.assert_awaited_once_with("openrouter", "anthropic/claude-haiku-5.5")
    assert engine.store.run(routine.id).status == "quiet"


@pytest.mark.asyncio
async def test_waking_the_computer_counts_as_a_start(tmp_path, monkeypatch):
    monkeypatch.setattr(module, "TICK_SECONDS", 0.01)
    engine, _, clock = wired(tmp_path, Model())
    engine.run_due = AsyncMock()
    engine.start()
    await asyncio.sleep(0.05)
    clock.now += timedelta(hours=8)
    await asyncio.sleep(0.05)
    engine.close()
    starts = [c.kwargs["starting"] for c in engine.run_due.call_args_list]
    assert starts[0] and starts.count(True) == 2


@pytest.mark.asyncio
async def test_the_tab_lists_saves_runs_and_deletes(tmp_path):
    engine, routine, _ = wired(tmp_path, Model([call()], NO_NEWS), at=["18:00"])
    listed = await engine.rpc_list({})
    mine = next(r for r in listed["routines"] if r["id"] == routine.id)
    assert mine["next"] == "2026-12-28T18:00:00" and mine["last"]["status"] == ""
    assert listed["servers"] == [{"id": "github", "status": "ready", "reads": 1}]
    assert (await engine.rpc_save({"routine": {"name": "x"}}))["field"] == "instruction"
    assert (await engine.rpc_run({"id": "nope"}))["code"] == "unknown_routine"
    assert (await engine.rpc_run({"id": routine.id}))["ok"]
    await spoken(engine)
    assert engine.store.run(routine.id).status == "quiet" and not engine.running
    await engine.rpc_delete({"id": routine.id})
    assert [r["id"] for r in (await engine.rpc_list({}))["routines"]] == ["github"]


@pytest.mark.asyncio
async def test_the_longest_list_fits_in_one_rpc_reply(tmp_path):
    engine, routine, _ = wired(tmp_path, Model())
    engine.store.delete(routine.id)
    long = {"name": "ñ" * MAX_NAME, "instruction": "á" * MAX_INSTRUCTION}
    for n in range(MAX_ROUTINES - 1):
        raw = {**long, "servers": ["github"], "at": ["09:00"]}
        saved = engine.store.save({**raw, "id": str(n)}, NOW)
        engine.store.update(saved.id, text="é" * 1000)
    reply = json.dumps(await engine.rpc_list({}), ensure_ascii=False)
    assert len(reply.encode()) < 15 * 1024


@pytest.mark.asyncio
async def test_by_voice_a_routine_is_known_by_its_name(tmp_path):
    engine, routine, _ = wired(tmp_path, Model([call()], NO_NEWS), at=["18:00"])
    # A change by voice gives only what changes: the rest of the routine stays.
    assert (await engine.by_voice("save", "prs", enabled=False, at=None))["id"] == routine.id
    kept = next(r for r in engine.store.routines() if r.id == routine.id)
    assert not kept.enabled and kept.at == ("18:00",) and kept.instruction == "Revisa mis PRs"
    made = await engine.by_voice(
        "save", "Correo", instruction="Mira el correo", servers=["github"], at=["09:00"]
    )
    assert made["ok"] and made["id"] != routine.id
    assert (await engine.by_voice("save", "Vacía"))["code"] == "invalid"
    assert (await engine.by_voice("run", "nadie"))["code"] == "unknown_routine"
    assert (await engine.by_voice("delete", "CORREO"))["ok"]
    names = [r["name"] for r in (await engine.by_voice("list"))["routines"]]
    assert "PRs" in names and "Correo" not in names
