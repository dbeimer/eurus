import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from livekit.agents import RunContext, function_tool, llm
from livekit.agents.llm import ToolError

from eurus.adapters.livekit import routines as module
from eurus.adapters.livekit.factory import build_routine_llm
from eurus.adapters.livekit.llm_text import chat_with_tools, complete
from eurus.adapters.livekit.proactive import queue_for
from eurus.adapters.livekit.routines import NO_NEWS, RoutineEngine
from eurus.application import proactive
from eurus.application.approvals import acts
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
        self.held, self.always = [], False
        self.add_server = AsyncMock(side_effect=lambda config: self.status[server])
        names = (*reads, *writes) if status == "ready" else ()
        self.tools = [self._tool(server, name) for name in names]

    def _tool(self, server, name):
        async def invoke(raw_arguments: dict, context: RunContext = None):
            return await self.call(name)

        async def hold(arguments, act, refused=None):
            self.held.append((name, arguments, act))
            self.refused = refused
            return f"card{len(self.held)}"

        schema = {"name": f"mcp_{server}_{name}", "description": "", "parameters": {}}
        tool = function_tool(invoke, raw_schema=schema)
        tool.mcp_server, tool.label = server, f"{name} en {server}"
        tool.run, tool.hold, tool.always = invoke, hold, self.always
        tool.asks = lambda arguments: self.always or acts(name, arguments)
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
        deduce=AsyncMock(return_value="[]"),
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


class AgentHost:
    """The ACP host as `AcpLLM` sees it: each prompt plays the next step, a text or an MCP call."""

    def __init__(self, *steps):
        self.steps, self.listeners, self.on_connect, self.calls = list(steps), [], [], []
        self.conversations, self.llm = 0, None

    async def call(self, op, **args):
        self.calls.append((op, args))
        if op in ("open", "reset"):
            existed = op == "open" and self.conversations > 0
            self.conversations += not existed
            sid = f"conv{self.conversations}"
            init = {"sessionId": sid}
            return {"session": args["id"], "existed": existed, "sessionId": sid, "init": init}
        if op == "prompt":
            asyncio.ensure_future(self._turn(args["id"], args["turnId"]))
        return {"ok": True}

    async def _turn(self, session, turn):
        def emit(ev, **kw):
            for cb in list(self.listeners):
                cb({"ev": ev, "id": session, "sub": "llm", **kw})

        while not isinstance(step := self.steps.pop(0), str):
            name, arguments = step
            handled = self.llm._bridge._handle("tools/call", {"name": name, "arguments": arguments})
            await handled
        chunk = {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": step}}
        emit("update", update=chunk)
        emit("turn_ended", turnId=turn, stopReason="end_turn")

    def ops(self, op):
        return [args for name, args in self.calls if name == op]


def in_agent(engine, host, tmp_path, monkeypatch):
    """The routine runs in a real `AcpLLM` against a fake host."""
    monkeypatch.setattr("eurus.config.paths.ACP_LLM_PATH", tmp_path / "acp_llm.json")
    engine.pipeline = {"llm_provider": "acp", "llm_model": "opus", "llm_effort": "low"}
    engine._chat, engine._deduce, engine._core = chat_with_tools, complete, lambda: host

    def build(*args):
        host.llm = build_routine_llm(*args)
        host.llm._client = host
        return host.llm

    engine._routine_llm = build


@pytest.mark.asyncio
async def test_an_acp_brain_runs_each_routine_in_a_session_of_its_own(tmp_path, monkeypatch):
    engine, routine, _ = wired(tmp_path, None)
    host = AgentHost("[]", ("mcp_github_search", {}), "Hay un PR con un check fallando.")
    in_agent(engine, host, tmp_path, monkeypatch)
    await engine.run_due(NOW, starting=True)
    opened = host.ops("open")[0]
    assert {args["id"] for args in host.ops("open")} == {opened["id"]}
    assert opened["id"].startswith(f"eurus-routine-{routine.id}-")
    assert (opened["kind"], opened["title"], opened["model"]) == ("routine", "PRs", "opus")
    assert [s["name"] for s in opened["mcpServers"]] == ["eurus-llm"]
    run = engine.store.run(routine.id)
    # What it may do is deduced in another conversation; the one kept is the run's.
    assert (run.status, run.session, run.profile) == ("told", "conv2", "Claude Code")
    assert host.ops("detach") == [{"id": opened["id"], "sub": "llm"}] and not host.ops("end")
    assert not list(tmp_path.glob("acp_routine-*"))  # the next one starts afresh


@pytest.mark.asyncio
async def test_the_last_session_opens_again_to_be_watched(tmp_path, monkeypatch):
    engine, routine, _ = wired(tmp_path, None)
    assert (await engine.rpc_session({"id": routine.id}))["code"] == "no_session"
    engine.store.update(routine.id, session="conv2", profile="Claude Code")
    host = AgentHost()
    engine._core = lambda: host
    assert await engine.rpc_session({"id": routine.id}) == {
        "ok": True,
        "session": "eurus-routine-conv2",
    }
    [opened] = host.ops("open")
    assert (opened["kind"], opened["resume"]) == ("routine", "conv2")
    assert (opened["routine"], opened["title"]) == (routine.id, "PRs")
    # The bubble asks for its own run, not for the last one.
    asked = {"id": routine.id, "session": "conv1", "profile": "Codex"}
    assert (await engine.rpc_session(asked))["session"] == "eurus-routine-conv1"
    assert host.ops("open")[-1]["profile"] == "Codex"
    host.call = AsyncMock(side_effect=RuntimeError("Resource not found"))
    assert (await engine.rpc_session({"id": routine.id}))["code"] == "expired"
    # The user went on with it and closed it: a plain conversation.
    gone = {"success": True, "session": "acp-1"}
    host.call = AsyncMock(side_effect=[RuntimeError("not_a_routine"), gone])
    assert (await engine.rpc_session(asked))["session"] == "acp-1"
    assert host.call.await_args.args == ("load",)
    live = SimpleNamespace(session="eurus-routine-x", conversation="conv3")
    engine._agents[routine.id] = live
    assert (await engine.rpc_session({"id": routine.id}))["session"] == "eurus-routine-x"
    engine._core = lambda: AgentHost()
    assert (await engine.rpc_session(asked))["session"] == "eurus-routine-conv1"


@pytest.mark.asyncio
async def test_with_a_project_it_runs_and_reads_there_with_or_without_servers(
    tmp_path, monkeypatch
):
    folder = tmp_path / "demo"
    folder.mkdir()
    engine, routine, _ = wired(tmp_path, None, servers=[], project="demo")
    engine._projects = lambda active=False: {"demo": str(folder)}
    monkeypatch.setattr(module, "resolve_profile", lambda name: {"command": "claude-agent-acp"})
    host = AgentHost("Hay dos pendientes.")
    in_agent(engine, host, tmp_path, monkeypatch)
    await engine.run_due(NOW, starting=True)
    assert host.ops("open")[0]["cwd"] == str(folder)
    asked = host.ops("prompt")[0]["content"]
    assert "«demo»" in asked and str(folder) in asked
    assert engine.store.run(routine.id).text == "Hay dos pendientes."
    # Codex does not read while it runs alone.
    monkeypatch.setattr(module, "resolve_profile", lambda name: {"command": "codex-acp"})
    await engine.run_now(routine)
    assert engine.store.run(routine.id).text == module.NO_SERVERS
    engine._projects = lambda active=False: {}
    await engine.run_now(routine)
    assert "no encuentro la carpeta del proyecto demo" in engine.store.run(routine.id).text


def working(tmp_path, monkeypatch, *steps, level="auto", **changes):
    folder = tmp_path / "demo"
    folder.mkdir()
    fields = {"servers": [], "project": "demo", "level": level, **changes}
    engine, routine, clock = wired(tmp_path, None, **fields)
    engine._projects = lambda active=False: {"demo": str(folder)}
    host = AgentHost(*steps)
    in_agent(engine, host, tmp_path, monkeypatch)
    return engine, routine, host, clock


async def done(engine):
    for _ in range(200):
        await asyncio.sleep(0.01)
        if not engine.running:
            return


@pytest.mark.parametrize("level", ["ask", "auto"])
@pytest.mark.asyncio
async def test_one_that_works_runs_in_its_project_with_its_level(tmp_path, monkeypatch, level):
    engine, routine, host, _ = working(
        tmp_path, monkeypatch, "[]", "Cambié la portada.", level=level, servers=["github"]
    )
    await engine.run_due(NOW, starting=True)
    assert engine.running == {routine.id}  # the tick does not wait for it
    await done(engine)
    opened = host.ops("open")[0]
    assert (opened["level"], opened["cwd"]) == (level, str(tmp_path / "demo"))
    assert opened["mcpOff"] == ["github"]
    run = engine.store.run(routine.id)
    assert (run.status, run.text) == ("told", "Cambié la portada.")  # no server was read


@pytest.mark.asyncio
async def test_work_that_failed_halfway_is_told_and_not_done_again(tmp_path, monkeypatch):
    engine, routine, host, _ = working(tmp_path, monkeypatch)

    async def dies(session, turn):
        for cb in list(host.listeners):
            cb({"ev": "turn_ended", "id": session, "sub": "llm", "turnId": turn, "error": "boom"})

    host._turn = dies
    for _ in range(2):  # told each time: each one may have changed something
        await engine.run_now(routine)
    assert len(host.ops("prompt")) == 2
    run = engine.store.run(routine.id)
    assert (run.status, run.pending, run.checked) == ("error", run.at, run.at)
    assert len([i for i in await spoken(engine) if "No se pudo terminar" in i]) >= 1


@pytest.mark.asyncio
async def test_work_cut_by_a_restart_is_told_not_done_again(tmp_path, monkeypatch):
    engine, routine, host, clock = working(tmp_path, monkeypatch)
    host._turn = AsyncMock()  # it never ends
    await engine.run_due(NOW, starting=True)
    await asyncio.sleep(0.1)
    run = engine.store.run(routine.id)
    assert (run.text, run.pending) == (module.CUT, run.at)
    later = NOW + timedelta(hours=1)
    assert engine.store.claim_due(later, True, engine.running) == []  # still at it, here
    clock.now = later
    after, _, _ = wired(tmp_path, None)
    after.clock, after._since = (lambda: later), later.isoformat()
    after._post = AsyncMock()
    await after._tell_unheard(later, None)
    assert module.CUT in after._post.await_args.args[3]


@pytest.mark.asyncio
async def test_the_wait_for_a_permission_does_not_count(tmp_path, monkeypatch):
    engine, routine, host, _ = working(tmp_path, monkeypatch, "Listo.", level="ask")
    monkeypatch.setattr(module, "WORK_SECONDS", 0.3)
    play = host._turn

    async def asks(session, turn):
        def emit(**msg):
            for cb in list(host.listeners):
                cb(msg)

        emit(ev="request", request={"id": "p1", "session": session})
        await asyncio.sleep(0.6)
        emit(ev="resolved", request="p1", session=session, option="yes")
        await play(session, turn)

    host._turn = asks
    await engine.run_now(routine)
    assert engine.store.run(routine.id).text == "Listo."

    async def hangs(session, turn):
        pass

    host._turn = hangs
    await engine.run_now(routine)
    assert "tardó demasiado" in engine.store.run(routine.id).text and host.ops("cancel")


@pytest.mark.parametrize(
    "error, text", [("routine_mode: no", module.NO_LEVEL), ("", module.NO_AGENT)]
)
@pytest.mark.asyncio
async def test_an_agent_that_cannot_work_so_says_it(tmp_path, monkeypatch, error, text):
    engine, routine, host, _ = working(tmp_path, monkeypatch)
    if error:
        host.call = AsyncMock(side_effect=RuntimeError(error))
    else:
        engine.pipeline["llm_provider"] = "anthropic"
    await engine.run_now(routine)
    run = engine.store.run(routine.id)
    assert (run.status, run.text, run.pending) == ("error", text, "")


@pytest.mark.asyncio
async def test_by_voice_letting_it_do_more_needs_a_yes(tmp_path):
    engine, routine, _ = wired(tmp_path, Model(), project="demo")
    engine._projects = lambda active=False: {"demo": "/x"}

    def level():
        return next(r.level for r in engine.store.routines() if r.id == routine.id)

    assert level() == "read"
    asked = await engine.by_voice("save", "PRs", level="auto")
    assert asked["code"] == "needs_confirmation" and level() == "read"
    assert (await engine.by_voice("save", "PRs", level="auto", confirmed=True))["ok"]
    assert level() == "auto"
    assert (await engine.by_voice("save", "PRs", level="ask"))["ok"] and level() == "ask"
    assert (await engine.by_voice("save", "PRs", project=""))["field"] == "level"


@pytest.mark.asyncio
async def test_the_project_is_one_with_a_card(tmp_path):
    engine, routine, _ = wired(tmp_path, Model())
    engine._projects = lambda active=False: {"demo": "/x"} if active else {"demo": "/x", "b": "/y"}
    assert (await engine.rpc_list({}))["projects"] == ["demo"]
    assert (await engine.by_voice("save", "PRs", project="otro"))["field"] == "project"
    assert (await engine.by_voice("save", "PRs", project="Demo"))["ok"]
    assert engine.store.routines()[-1].project == "demo"
    assert (await engine.by_voice("save", "PRs", project=""))["ok"]
    assert engine.store.routines()[-1].project == ""


@pytest.mark.asyncio
async def test_each_notice_leads_to_its_own_session_once(tmp_path, monkeypatch):
    engine, routine, _ = wired(tmp_path, None)
    engine.runtime.agent.on_routine = Mock()
    host = AgentHost("[]", ("mcp_github_search", {}), "Hay un PR con un check fallando.")
    in_agent(engine, host, tmp_path, monkeypatch)
    await engine.run_due(NOW, starting=True)
    [entry] = engine.queue.entries
    await spoken(engine)
    run = {"id": routine.id, "name": "PRs", "at": NOW.isoformat()}
    told = {**run, "session": "conv2", "profile": "Claude Code"}
    engine.runtime.agent.on_routine.assert_called_once_with(told)
    # Told with the summary, which does not go by `deliver`.
    source = engine.queue.sources[module.SOURCE]
    source._linked.clear()
    await source.on_stage(entry, "spoken")
    assert engine.runtime.agent.on_routine.call_count == 2


@pytest.mark.parametrize(("status", "fix"), [("unavailable", "mcp"), ("ready", "routines")])
@pytest.mark.asyncio
async def test_one_that_failed_before_its_session_leads_to_settings(tmp_path, status, fix):
    mcp = FakeMCP(status=status, reads=())
    engine, routine, _ = wired(tmp_path, Model(), mcp=mcp)
    engine.store.update(routine.id, session="vieja", profile="Claude Code")
    engine.runtime.agent.on_routine = Mock()
    await engine.run_due(NOW, starting=True)
    await spoken(engine)
    [(run,)] = [c.args for c in engine.runtime.agent.on_routine.call_args_list]
    assert run["fix"] == fix and "session" not in run
    assert engine.store.run(routine.id).session == ""


@pytest.mark.asyncio
async def test_an_agent_that_cannot_be_limited_and_realtime_ask_for_another(tmp_path):
    engine, routine, _ = wired(tmp_path, Model())
    engine._deduce = AsyncMock(side_effect=RuntimeError("host ACP: routine_agent: only Claude"))
    await engine.run_due(NOW, starting=True)
    assert "elige Claude Code" in engine.store.run(routine.id).text
    engine.runtime.session.llm = object()  # realtime
    await engine.run_now(routine)
    assert "elegir su modelo" in engine.store.run(routine.id).text


@pytest.mark.asyncio
async def test_a_model_chosen_for_routines_is_used_whatever_the_brain(tmp_path):
    engine, routine, _ = wired(tmp_path, Model([call()], NO_NEWS))
    engine.pipeline = {"llm_provider": "acp"}
    engine.options["model"] = "openrouter/anthropic/claude-haiku-5.5"
    engine._llm_for = AsyncMock()
    await engine.run_now(routine)
    engine._llm_for.assert_awaited_once_with("openrouter", "anthropic/claude-haiku-5.5")
    assert engine.store.run(routine.id).status == "quiet"


# ─── What the user asked for, and nothing else ───────────────────────────────

MAIL = "Cada mañana envía el resumen a ana@x.pe"
SEND = "mcp_gmail_send"


def mailing(tmp_path, *steps, granted=None, instruction=MAIL, **kw):
    """A routine on a mail server whose deduction answers `granted`."""
    mcp = FakeMCP(server="gmail", reads=("search",), writes=("send", "draft", "delete"))
    chat = Model(*steps)
    fields = {"instruction": instruction, "servers": ["gmail"], **kw}
    engine, routine, clock = wired(tmp_path, chat, mcp=mcp, **fields)
    fixed = {"tool": SEND, "fixed": {"to": "ana@x.pe"}, "free": ["subject", "body"]}
    asked = [fixed] if granted is None else granted
    engine._deduce = AsyncMock(return_value=f"```json\n{json.dumps(asked)}\n```")
    return engine, routine, clock, chat


def sending(**arguments):
    given = {"to": "ana@x.pe", "body": "Hola", **arguments}
    return call(SEND, json.dumps(given))


def did(engine):
    return [c.args[0] for c in engine.runtime.mcp.call.call_args_list]


@pytest.mark.asyncio
async def test_what_was_asked_is_done_and_what_was_not_is_refused(tmp_path):
    steps = ([call("mcp_gmail_delete")], [sending(cc=[])], "Le envié el resumen a Ana.")
    engine, routine, _, chat = mailing(tmp_path, *steps)
    await engine.run_due(NOW, starting=True)
    assert chat.tools == ["mcp_gmail_search", SEND, "recall"]
    assert did(engine) == ["send"] and chat.contexts[1].items[-1].is_error
    run = engine.store.run(routine.id)
    assert [d["state"] for d in run.done] == ["done"] and run.checked == NOW.isoformat()
    assert len(await spoken(engine)) == 1 and engine.store.run(routine.id).pending == ""


@pytest.mark.parametrize(
    "extra", [{"to": "otro@x.pe"}, {"bcc": "otro@x.pe"}, {"to": ["ana@x.pe", "otro@x.pe"]}]
)
@pytest.mark.asyncio
async def test_another_destination_waits_on_a_card_however_it_was_asked(tmp_path, extra):
    engine, routine, _, chat = mailing(tmp_path, [sending(**extra)], NO_NEWS)
    await engine.run_due(NOW, starting=True)
    [(name, arguments, act)] = engine.runtime.mcp.held
    assert did(engine) == [] and arguments == {"to": "ana@x.pe", "body": "Hola", **extra}
    assert chat.contexts[1].items[-1].output.startswith("waiting")
    [instructions] = await spoken(engine)  # told although the model kept it to itself
    assert "a la espera de tu sí" in instructions and "card1" in instructions
    # Their yes, long after the routine ended, leaves it as done.
    await act()
    assert did(engine) == ["send"]
    assert [d["state"] for d in engine.store.run(routine.id).done] == ["done"]


@pytest.mark.parametrize("state, said", [("rejected", "rechazaste"), ("cancelled", "sin tu sí")])
@pytest.mark.asyncio
async def test_a_card_closed_without_a_yes_no_longer_waits(tmp_path, state, said):
    steps = ([sending(to="otro@x.pe")], "Espera tu sí.", NO_NEWS)
    engine, routine, _, chat = mailing(tmp_path, *steps, agent_state="speaking")
    await engine.run_due(NOW, starting=True)
    engine.runtime.mcp.refused("card1", state)
    assert [d["state"] for d in engine.store.run(routine.id).done] == [state]
    assert said in (await engine.rpc_list({}))["routines"][-1]["last"]["text"]
    engine.runtime.session.agent_state = "listening"
    engine.queue.on_listening()
    [instructions] = await spoken(engine)
    assert "No longer waiting" in instructions and "card1" not in instructions
    await engine.run_now(routine)
    assert module.STATES[state] in chat.contexts[-1].items[-1].text_content


@pytest.mark.asyncio
async def test_nothing_deduced_is_asked_again_on_the_next_run(tmp_path):
    steps = ([call("mcp_gmail_search")], NO_NEWS, [sending()], "Le escribí a Ana.")
    engine, routine, _, _ = mailing(tmp_path, *steps)
    right = engine._deduce.return_value
    engine._deduce.return_value = "[]"
    await engine.run_due(NOW, starting=True)
    engine._deduce.return_value = right
    await engine.run_now(routine)
    assert did(engine) == ["search", "send"]


@pytest.mark.asyncio
async def test_without_a_destination_or_on_a_strict_server_it_always_waits(tmp_path):
    open_ended = [{"tool": SEND, "fixed": {}, "free": ["to", "body"]}]
    engine, _, _, _ = mailing(tmp_path, [sending()], "Listo.", granted=open_ended)
    await engine.run_due(NOW, starting=True)
    assert len(engine.runtime.mcp.held) == 1 and did(engine) == []
    (tmp_path / "b").mkdir()
    engine, _, _, _ = mailing(tmp_path / "b", [sending()], "Listo.")
    for tool in engine.runtime.mcp.tools:
        tool.always = True
    await engine.run_due(NOW, starting=True)
    assert len(engine.runtime.mcp.held) == 1 and did(engine) == []


@pytest.mark.asyncio
async def test_a_draft_that_was_asked_for_needs_no_yes(tmp_path):
    drafts = [{"tool": "mcp_gmail_draft", "fixed": {}, "free": ["body"]}]
    steps = ([call("mcp_gmail_draft", '{"to": "x@x.pe"}')], "Dejé un borrador.")
    engine, _, _, _ = mailing(tmp_path, *steps, granted=drafts, instruction="Deja un borrador")
    await engine.run_due(NOW, starting=True)
    assert did(engine) == ["draft"] and not engine.runtime.mcp.held


@pytest.mark.asyncio
async def test_what_it_may_do_is_deduced_once_from_the_users_words_alone(tmp_path):
    engine, routine, _, chat = mailing(tmp_path, *([call("mcp_gmail_search")], NO_NEWS) * 3)
    await engine.run_due(NOW, starting=True)
    asked = engine._deduce.call_args.args[1].items[-1].text_content
    assert MAIL in asked and "mcp_gmail_search" not in asked and SEND in asked
    await engine.run_now(routine)
    assert engine._deduce.await_count == 1
    changed = engine.store.save(
        {"id": routine.id, "name": "PRs", "instruction": "Revisa", "servers": ["gmail"],
         "on_start": True, "grants": [{"tool": SEND}], "grants_for": "x"}, NOW,
    )  # fmt: skip
    engine._deduce.return_value = "[]"
    await engine.run_now(changed)
    assert engine._deduce.await_count == 2 and SEND not in chat.tools
    [listed] = [r for r in (await engine.rpc_list({}))["routines"] if r["id"] == routine.id]
    assert not [k for k in listed if k.startswith("grants")]


@pytest.mark.asyncio
async def test_a_deduction_that_cannot_be_read_gives_nothing(tmp_path):
    engine, routine, _, chat = mailing(tmp_path)
    engine._deduce.return_value = "Claro, puede enviar lo que quiera."
    await engine.run_due(NOW, starting=True)
    assert engine.store.run(routine.id).status == "error" and chat.contexts == []


# ─── Nothing is done twice ───────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_run_that_did_something_is_not_tried_again(tmp_path):
    engine, routine, _, chat = mailing(tmp_path, [sending()], "")  # then the model goes silent
    await engine.run_due(NOW, starting=True)
    assert did(engine) == ["send"] and len(chat.contexts) == 2
    [instructions] = await spoken(engine)
    assert "Hecho: send en gmail" in instructions


@pytest.mark.asyncio
async def test_the_same_call_twice_in_a_run_is_made_once(tmp_path):
    engine, _, _, chat = mailing(tmp_path, [sending()], [sending()], "Enviado.")
    await engine.run_due(NOW, starting=True)
    assert did(engine) == ["send"] and chat.contexts[2].items[-1].is_error


@pytest.mark.asyncio
async def test_a_failed_action_is_said_as_not_confirmed(tmp_path):
    engine, routine, _, _ = mailing(tmp_path, [sending()], "")
    engine.runtime.mcp.call.side_effect = ToolError("timeout")
    await engine.run_due(NOW, starting=True)
    assert did(engine) == ["send"]
    assert "Sin confirmar: send en gmail" in engine.store.run(routine.id).text


def restarted(tmp_path, clock, *steps):
    """Eurus starts again over the same file."""
    runtime, _ = make_runtime(agent_state="listening")
    runtime.mcp = FakeMCP(server="gmail", writes=("send",))
    runtime.session.llm = Mock(spec=llm.LLM)
    runtime.session.current_agent = runtime.agent
    store = RoutineStore(tmp_path / "routines.json")
    return RoutineEngine(
        runtime, store, queue=queue_for(runtime), options={"model": ""}, pipeline={},
        chat=Model(*steps), deduce=AsyncMock(), clock=lambda: clock.now,
    )  # fmt: skip


@pytest.mark.asyncio
async def test_what_it_did_and_nobody_heard_is_told_at_the_next_start_not_done_again(tmp_path):
    engine, routine, clock, _ = mailing(tmp_path, [sending()], "Le envié el resumen a Ana.")
    engine.runtime.session.agent_state = "speaking"  # never gets to say it
    await engine.run_due(NOW, starting=True)
    clock.now += timedelta(minutes=10)
    again = restarted(tmp_path, clock)
    await again.run_due(clock.now, starting=True)
    [instructions] = await spoken(again)
    assert "Le envié el resumen a Ana." in instructions and did(again) == []
    await again.run_due(clock.now, starting=False)
    assert len(await spoken(again)) == 1 and again.store.run(routine.id).pending == ""


@pytest.mark.asyncio
async def test_a_run_cut_in_the_middle_of_an_action_is_told_not_repeated(tmp_path):
    engine, routine, clock, _ = mailing(tmp_path, [sending()])
    reached = asyncio.Event()

    async def hang(name):
        reached.set()
        await asyncio.sleep(60)

    engine.runtime.mcp.call.side_effect = hang
    cut = asyncio.ensure_future(engine.run_due(NOW, starting=True))
    await reached.wait()
    cut.cancel()
    clock.now += timedelta(minutes=10)
    again = restarted(tmp_path, clock)
    await again.run_due(clock.now, starting=True)
    [instructions] = await spoken(again)
    assert "Sin confirmar: send en gmail" in instructions and did(again) == []


@pytest.mark.asyncio
async def test_the_next_run_knows_what_the_earlier_ones_did(tmp_path):
    steps = ([sending()], "Enviado.", [call("mcp_gmail_search")], NO_NEWS)
    engine, routine, clock, chat = mailing(tmp_path, *steps)
    await engine.run_due(NOW, starting=True)
    clock.now += timedelta(days=1)
    await engine.run_due(clock.now, starting=True)
    request = chat.contexts[2].items[1].text_content
    assert f"{NOW.isoformat()} [done] send en gmail" in request


@pytest.mark.asyncio
async def test_with_an_acp_brain_what_acts_goes_by_the_connection_that_stays(tmp_path, monkeypatch):
    engine, _, _, _ = mailing(tmp_path, [sending()], "Enviado.")
    own = FakeMCP(server="gmail", writes=("send", "draft"))
    own.start, own.aclose = AsyncMock(return_value=own), AsyncMock()
    engine.runtime.mcp.direct, engine.runtime.mcp.token_source = {}, None
    monkeypatch.setattr(module, "MCPManager", lambda *_, **__: own)
    await engine.run_due(NOW, starting=True)
    assert did(engine) == ["send"] and not own.call.called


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
