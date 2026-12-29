"""Task sessions in the host: what is launched, what is saved and what `load` refuses."""

import asyncio
import json

import pytest

from eurus.code_agents.host import confine
from eurus.code_agents.host import core as C
from eurus.code_agents.host import sessions as S
from eurus.code_agents.host.core import Core, HostError, Session, saved


@pytest.fixture
def core(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    c = Core()
    c.persisting = False
    monkeypatch.setattr(S, "CORE", c)
    return c


@pytest.fixture
def launched(monkeypatch):
    """Commands the host would spawn, with a fake agent behind them."""
    seen = []

    class FakeConn:
        def __init__(self):
            self.count = 0

        async def request(self, method, params):
            if method == "initialize":
                return {"agentCapabilities": {"loadSession": True}}
            self.count += 1
            return {"sessionId": f"conv-{len(seen)}-{self.count}"}

        def kill(self):
            pass

        def notify(self, *_):
            pass

    async def spawn(profile, cwd, on):
        seen.append(profile)
        return FakeConn()

    monkeypatch.setattr(S.Conn, "spawn", spawn)
    monkeypatch.setattr(confine, "available", lambda: True)
    return seen


def opts(tmp_path, **kw) -> S.OpenOpts:
    project = tmp_path / "proyecto"
    task = project / "tareas" / "t1"
    task.mkdir(parents=True, exist_ok=True)
    msg = {"id": "t", "kind": "task", "task": "demo/t1", "cwd": str(project),
           "writable": [str(task)], **kw}  # fmt: skip
    return S.OpenOpts.from_msg(msg)


@pytest.mark.asyncio
async def test_open_respawn_and_restore_launch_protected(core, launched, tmp_path):
    await S.open_session(opts(tmp_path, isolate=True))
    s = core.sessions["t"]
    await S.respawn("t", s.gen)
    data = json.loads(json.dumps(saved(s)))
    S.end("t")
    await S.open_session(S.restore_opts(data))
    assert [p["command"] for p in launched] == [confine.SANDBOX_EXEC] * 3
    r = core.sessions["t"]
    assert (r.kind, r.task, r.worktree) == ("task", "demo/t1", None)
    assert r.cwd in launched[-1]["args"][1]
    listed = S.list_sessions()[0]
    assert (listed["kind"], listed["task"]) == ("task", "demo/t1")


@pytest.mark.asyncio
async def test_a_task_session_needs_the_sandbox(core, launched, tmp_path, monkeypatch):
    monkeypatch.setattr(confine, "available", lambda: False)
    with pytest.raises(HostError, match="task_confine_unavailable"):
        await S.open_session(opts(tmp_path))
    assert not launched and not core.sessions


def test_old_saved_sessions_load_as_before():
    o = S.restore_opts({"id": "a", "cwd": "/x", "sessionId": "s"})
    assert (o.kind, o.task, o.writable, o.protected) == (None, None, [], [])


@pytest.mark.asyncio
async def test_load_neither_reuses_a_task_session_nor_strips_its_conversation(
    core, launched, tmp_path
):
    await S.open_session(opts(tmp_path))
    task = core.sessions["t"]
    conversation, folder = task.session_id, task.cwd
    with pytest.raises(S.LoadError, match="task_session"):
        await S.load_into("t", "otra")
    plain = await S.open_session(S.OpenOpts(cwd=folder, isolate=False))
    with pytest.raises(S.LoadError, match="task_session"):
        await S.load_into(plain["session"], conversation)
    loaded = await S.load("otra", folder, None, None)
    assert loaded["session"] == plain["session"]
    S.end("t")
    loaded = await S.load(conversation, folder, None, None)
    again = core.sessions[loaded["session"]]
    assert (again.kind, again.task) == ("task", "demo/t1")
    assert launched[-1]["command"] == confine.SANDBOX_EXEC


@pytest.mark.asyncio
async def test_host_writes_of_a_task_session_follow_the_rules(core, launched, tmp_path):
    await S.open_session(opts(tmp_path))
    s = core.sessions["t"]
    inbound = S._Inbound("t", s.gen)
    loop = asyncio.get_running_loop()
    folder = tmp_path / "proyecto"
    ok, no = loop.create_future(), loop.create_future()
    inbound.write(str(folder / "tareas" / "t1" / "plan.md"), "", True, "plan", ok)
    inbound.write(str(folder / "a.py"), "", True, "x", no)
    assert ok.result() == "plan" and no.result() is None and not core.pending


@pytest.mark.asyncio
async def test_eurus_mcp_is_marked_only_for_task_sessions(core, monkeypatch):
    monkeypatch.setattr(S.store, "read", lambda: {"mcpServers": {}})
    core.eurus_mcp = {"name": "eurus", "command": "x", "env": []}
    core.sessions["t"] = Session(id="t", kind="task")
    core.sessions["p"] = Session(id="p")
    assert S.session_mcp("t")[1][0]["env"] == [{"name": "EURUS_SESSION_KIND", "value": "task"}]
    assert S.session_mcp("p")[1][0]["env"] == []
    assert C.task_conversations() == {}


def test_eurus_mcp_setting_and_memory(core, monkeypatch, tmp_path):
    monkeypatch.setattr(C, "dir", lambda: tmp_path)
    core.persisting = True
    core.announce_mcp({"name": "eurus", "command": "x", "env": []})
    core.eurus_mcp = None
    core.recall_mcp()
    monkeypatch.setattr(S.store, "read", lambda: {"mcpServers": {}})
    assert [m["name"] for m in S.mcp_servers()] == ["eurus"]
    monkeypatch.setattr(S.store, "read", lambda: {"mcpServers": {}, "eurusTools": False})
    assert S.mcp_servers() == []


# ── From the analysis to the code, in the same session ──────────────────────


class Agent:
    """An agent with models, `/compact` and tokens; `fails` breaks one step."""

    def __init__(self, log, fails):
        self.log, self.fails, self.model = log, fails, "grande"

    def _state(self):
        models = [{"value": m, "name": m.title()} for m in ("grande", "rapido")]
        option = {"id": "model", "category": "model", "type": "select",
                  "currentValue": self.model, "options": models}  # fmt: skip
        return {"configOptions": [option]}

    async def request(self, method, params):
        what = params.get("prompt", [{}])[-1].get("text") or params.get("value") or ""
        self.log.append((method, what))
        if self.fails == (method, what) or self.fails == method:
            raise S.AcpError("roto")
        if method == "initialize":
            return {"agentCapabilities": {"loadSession": True}}
        if method == "session/set_config_option":
            self.model = params["value"]
        if method == "session/prompt":
            count = {"inputTokens": 10, "outputTokens": 5, "cachedReadTokens": 100}
            return {"stopReason": "end_turn", "usage": count}
        return {"sessionId": "conv", **self._state()}

    def kill(self):
        self.log.append(("kill", ""))

    def notify(self, *_):
        pass


@pytest.fixture
def agent(core, monkeypatch):
    out = type("Spy", (), {"log": [], "commands": [], "fails": None})()

    async def spawn(profile, cwd, on):
        out.commands.append((profile["command"], cwd))
        return Agent(out.log, out.fails)

    monkeypatch.setattr(S.Conn, "spawn", spawn)
    monkeypatch.setattr(confine, "available", lambda: True)
    return out


async def analysed(core, tmp_path):
    await S.open_session(opts(tmp_path))
    s = core.sessions["t"]
    s.commands = [{"name": "compact"}]
    await S.prompt("t", "analiza", "turn-1", None, None)
    await asyncio.sleep(0.01)
    return s


@pytest.mark.asyncio
async def test_to_code_compacts_reopens_without_protection_changes_model_and_hands_off(
    core, agent, tmp_path
):
    s = await analysed(core, tmp_path)
    s.held = [{"message": "Aprobado", "turn": "turn-ack-1"}]
    agent.log.clear()
    out = await S.to_code("t", "Encargo", "turn-code-1", "rapido")
    await asyncio.sleep(0.01)
    assert [x for x in agent.log if x[0] != "initialize"] == [
        ("session/prompt", "/compact"), ("kill", ""), ("session/load", ""),
        ("session/set_config_option", "grande"), ("session/set_config_option", "rapido"),
        ("session/prompt", "Encargo"),
    ]  # fmt: skip
    assert agent.commands[0][0] == confine.SANDBOX_EXEC != agent.commands[-1][0]
    assert (s.id, s.kind, s.session_id, s.model()) == ("t", "code", "conv", "rapido")
    assert not s.held and "conv" not in C.task_conversations()
    assert out["spent"]["tokens"]["input"] == 10 and out["model"] == "rapido"
    assert core.notices[-1][0]["turnId"] == "turn-code-1"
    assert core.notices[-1][0]["spent"]["tokens"]["cacheRead"] == 100


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fails",
    [("session/prompt", "/compact"), "session/load", ("session/set_config_option", "rapido")],
)
async def test_to_code_that_fails_leaves_the_analysis_protected(core, agent, tmp_path, fails):
    s = await analysed(core, tmp_path)
    s.conn.fails = agent.fails = fails
    with pytest.raises(HostError, match="roto"):
        await S.to_code("t", "Encargo", model="rapido")
    assert (s.kind, s.starting, s.busy) == ("task", False, False) and s.writable
    assert "conv" in C.task_conversations()
    assert agent.commands[-1][0] == confine.SANDBOX_EXEC or s.conn is None


@pytest.mark.asyncio
async def test_to_code_waits_for_open_questions_and_closes_the_one_it_answers(
    core, agent, tmp_path
):
    s = await analysed(core, tmp_path)
    s.question = {"id": "q-1", "card": {"kind": "code", "title": "c"}, "turn": ""}
    with pytest.raises(HostError, match="waiting_answer"):
        await S.to_code("t", "Encargo")
    assert s.kind == "task" and s.question
    await S.to_code("t", "Encargo", request="q-1")
    assert s.kind == "code" and s.question is None


@pytest.mark.asyncio
async def test_to_code_starts_from_the_files_when_the_agent_cannot_compact(core, agent, tmp_path):
    s = await analysed(core, tmp_path)
    s.commands = []
    agent.log.clear()
    await S.to_code("t", "Encargo")
    assert ("session/prompt", "/compact") not in agent.log and s.kind == "code"


def test_spent_adds_turns_and_never_makes_up_tokens():
    from eurus.code_agents.host import acp

    first = acp.spent({}, {"stopReason": "end_turn"}, 2, "m")
    assert first == {"seconds": 2, "model": "m"}  # not reported: not zero
    row = {"model": "real", "token_count": {"inputTokens": 3, "cachedInputTokens": 4}}
    compacted = {"usage": {"inputTokens": 0}, "_meta": {"quota": {"model_usage": [row]}}}
    again = acp.spent(first, compacted, 1, "m")
    assert again["seconds"] == 3 and again["model"] == "real"
    assert again["tokens"] == {"input": 3, "output": 0, "cacheRead": 4, "cacheWrite": 0}
