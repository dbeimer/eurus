"""Routine sessions in the host: nothing of the agent's own while they run alone, one per routine,
and a plain session once anybody writes in them."""

import asyncio
import json

import pytest

from eurus.code_agents.host import core as C
from eurus.code_agents.host import server
from eurus.code_agents.host import sessions as S
from eurus.code_agents.host.acp import AcpError
from eurus.code_agents.host.core import Client, Core, HostError

MCP = [{"type": "http", "name": "eurus-llm", "url": "http://x", "headers": []}]
CLAUDE = {"id": "c", "name": "Claude Code", "command": "claude-agent-acp", "args": []}
CODEX = {"id": "x", "name": "Codex", "command": "codex-acp", "args": []}


class Writer:
    def __init__(self):
        self.sent = []

    def is_closing(self):
        return False

    def write(self, line):
        self.sent.append(json.loads(line))

    def close(self):
        pass


@pytest.fixture
def core(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    c = Core()
    for module in (S, server):
        monkeypatch.setattr(module, "CORE", c)
    c.clients = {1: Client(Writer()), 2: Client(Writer())}
    monkeypatch.setattr(S.store, "read", lambda: {"profiles": [CLAUDE, CODEX]})
    return c


@pytest.fixture
def agent(monkeypatch):
    """What the fake agent was launched with and asked."""
    seen = {"profiles": [], "calls": [], "killed": 0, "cwds": [], "fails": None, "mode": "auto"}

    class FakeConn:
        async def request(self, method, params):
            seen["calls"].append((method, params))
            if method == seen["fails"] and "_meta" not in params:  # only without the limits
                raise AcpError("no")
            if method == "initialize":
                return {
                    "agentCapabilities": {"loadSession": True, "mcpCapabilities": {"http": True}}
                }
            if method == "session/prompt":
                return {"stopReason": "end_turn"}
            if method == "session/set_config_option" and params["configId"] == "mode":
                seen["mode"] = params["value"]
            modes = [{"value": m, "name": m} for m in ("auto", "default", "read-only", "agent")]
            mode = {"id": "mode", "options": modes, "currentValue": seen["mode"]}
            return {"sessionId": f"conv-{len(seen['calls'])}", "configOptions": [mode]}

        def kill(self):
            seen["killed"] += 1

        def notify(self, *_):
            pass

    async def spawn(profile, cwd, on):
        seen["profiles"].append(profile)
        seen["cwds"].append(cwd)
        seen["mode"] = "auto"
        return FakeConn()

    monkeypatch.setattr(S.Conn, "spawn", spawn)
    return seen


def op(name, cid=1, **args):
    return server.handle(cid, name, args)


def start(cid=1, **args):
    asked = {
        "id": "r",
        "llm": True,
        "kind": "routine",
        "title": "Correo",
        "routine": "correo",
        "mcpServers": MCP,
    }
    return op("open", cid, **{**asked, "profile": "c", **args})


async def ran(**args):
    """A routine that already ran: it read something and nobody runs it any more."""
    await start(**args)
    sid = args.get("id", "r")
    await op("prompt", id=sid, content="revisa", turnId="llm-1")
    await settle()


async def settle():
    for _ in range(20):
        await asyncio.sleep(0)


def prompts(agent):
    sent = [p["prompt"] for m, p in agent["calls"] if m == "session/prompt"]
    return ["\n".join(b["text"] for b in blocks) for blocks in sent]


def options(agent, method):
    params = [p for m, p in agent["calls"] if m == method][-1]
    return params["_meta"]["claudeCode"]["options"]


@pytest.mark.asyncio
async def test_it_has_no_commands_files_web_nor_skills(core, agent):
    await start(skills="/skills")
    for given in (options(agent, "session/new"),):
        assert given["tools"] == ["ToolSearch"] and "skills" not in given
        assert given["allowedTools"] == ["mcp__eurus-llm", "ToolSearch"]
        assert given["settingSources"] == [] and given["strictMcpConfig"]
    await S.reset("r")
    assert options(agent, "session/new")["tools"] == ["ToolSearch"]
    await S.respawn("r", core.sessions["r"].gen)
    assert options(agent, "session/load")["tools"] == ["ToolSearch"]
    # The voice brain keeps its own.
    await op("open", id="eurus-llm", llm=True, mcpServers=MCP, profile="c")
    assert "Bash" in options(agent, "session/new")["tools"]


@pytest.mark.asyncio
async def test_what_it_still_asks_for_is_refused_by_the_host(core, agent):
    await start()
    inbound = S._Inbound("r", core.sessions["r"].gen)

    def asked(tool, kind="execute"):
        reply = asyncio.get_running_loop().create_future()
        call = {"toolCallId": "1", "kind": kind, "_meta": {"claudeCode": {"toolName": tool}}}
        allow = [{"kind": "allow_once", "optionId": "yes"}]
        inbound.permission({"toolCall": call, "options": allow}, reply)
        return reply.result()

    assert asked("mcp__eurus-llm__mcp_gmail_search") == "yes"
    assert [asked(t) for t in ("Bash", "Read", "WebFetch", "Skill", "mcp__otro__x")] == [None] * 5
    write = asyncio.get_running_loop().create_future()
    inbound.write("/tmp/a", "", True, "x", write)
    assert write.result() is None and not core.pending


@pytest.mark.asyncio
async def test_codex_goes_without_shell_files_or_web_and_others_are_refused(core, agent):
    await start(profile="x")
    env = agent["profiles"][-1]["env"]
    script = C.dir().joinpath("codex-routine").read_text()
    assert env["INITIAL_AGENT_MODE"] == "read-only"
    for off in ('"shell_tool": false', '"unified_exec": false', '"web_search": "disabled"'):
        assert off in script
    other = {"id": "o", "name": "OpenCode", "command": "opencode", "args": ["acp"]}
    S.store.read = lambda: {"profiles": [other]}
    with pytest.raises(HostError, match="routine_agent"):
        await start(id="r2", profile="o")
    assert "r2" not in core.sessions


@pytest.mark.asyncio
async def test_in_a_project_it_reads_its_folder_and_nothing_else(core, agent, tmp_path):
    project = tmp_path / "proyecto"
    project.mkdir()
    (tmp_path / "fuera.txt").write_text("secreto")
    (project / "enlace.txt").symlink_to(tmp_path / "fuera.txt")
    await start(cwd=str(project))
    given = options(agent, "session/new")
    assert given["tools"] == ["ToolSearch", "Read", "Glob", "Grep"]
    assert given["allowedTools"] == ["mcp__eurus-llm", "ToolSearch"]  # outside, it asks
    inbound = S._Inbound("r", core.sessions["r"].gen)
    reply = asyncio.get_running_loop().create_future()
    call = {"toolCallId": "1", "kind": "read", "_meta": {"claudeCode": {"toolName": "Read"}}}
    allow = [{"kind": "allow_once", "optionId": "yes"}]
    inbound.permission({"toolCall": call, "options": allow}, reply)
    assert reply.result() is None
    inside = [project / "a.md", project / "enlace.txt", project / ".." / "fuera.txt", tmp_path]
    assert [inbound.readable(str(p)) for p in inside] == [True, False, False, False]
    write = asyncio.get_running_loop().create_future()
    inbound.write(str(project / "a.md"), "", True, "x", write)
    assert write.result() is None
    # Without a project, no file at all.
    await start(id="r2", routine="otra")
    assert not S._Inbound("r2", core.sessions["r2"].gen).readable(str(C.dir() / "llm" / "x"))


@pytest.mark.parametrize("turn", [None, "turn-1", "flow-1", "direct-1"])
@pytest.mark.asyncio
async def test_anyone_goes_on_with_it_once_it_ran(core, agent, turn):
    await ran()
    assert S.target(None) is None  # a message without a session does not land here
    assert not (await op("prompt", id="r", content="haz otra cosa", turnId=turn)).get("error")
    s = core.sessions["r"]
    assert (s.kind, s.llm, agent["mode"]) == (None, False, "default")


@pytest.mark.asyncio
async def test_touching_its_mode_goes_on_with_it_too(core, agent):
    await ran()
    assert not (await op("set_option", id="r", configId="mode", value="auto")).get("error")
    assert core.sessions["r"].kind is None and agent["mode"] == "auto"


@pytest.fixture
def project(tmp_path):
    folder = tmp_path / "proyecto"
    folder.mkdir()
    return str(folder)


SHARED = {"type": "http", "name": "github", "url": "http://g", "headers": []}


@pytest.mark.parametrize(
    "profile, level, mode",
    [
        ("c", "ask", "default"),
        ("c", "auto", "auto"),
        ("x", "ask", "read-only"),
        ("x", "auto", "agent"),
    ],
)
@pytest.mark.asyncio
async def test_one_that_works_is_a_plain_session_in_its_mode(
    core, agent, project, monkeypatch, profile, level, mode
):
    other = {**SHARED, "name": "gmail"}
    monkeypatch.setattr(S, "mcp_servers", lambda: [SHARED, other])
    await start(cwd=project, level=level, profile=profile, mcpOff=["gmail"])
    s = core.sessions["r"]
    assert (s.kind, s.llm, s.hidden, s.level) == ("routine", False, True, level)
    [new] = [p for m, p in agent["calls"] if m == "session/new"]
    # Its own servers go only through Eurus, which holds them to what the routine asks for.
    assert [m["name"] for m in new["mcpServers"]] == ["github", "eurus-llm"]
    given = new.get("_meta", {}).get("claudeCode", {}).get("options", {})
    assert "tools" not in given and agent["mode"] == mode
    # By itself it would not ask about these: a rule of its own makes it.
    assert ("settings" in given) == (level == "auto")
    agent["mode"] = "otro"
    await S.reset("r")
    assert agent["mode"] == mode

    await op("attach", cid=2, id="r", sub="llm")
    await op("prompt", id="r", content="trabaja", turnId="llm-1")
    await settle()
    assert (await op("prompt", id="r", content="x", turnId="turn-1"))["error"] == "busy"
    assert (await op("set_option", id="r", configId="mode", value="auto"))["error"] == "busy"
    assert S.list_sessions()[0]["busy"]
    await op("detach", cid=2, id="r", sub="llm")
    assert (await op("prompt", id="r", content="sigue", turnId="turn-2"))["turnId"] == "turn-2"
    s = core.sessions["r"]
    assert (s.kind, s.hidden, s.llm_mcp, s.mcp_off) == (None, False, [], [])
    assert agent["mode"] == mode
    loaded = [p for m, p in agent["calls"] if m in ("session/load", "session/new")][-1]
    assert [m["name"] for m in loaded["mcpServers"]] == ["github", "gmail"]
    assert ("settings" in json.dumps(loaded.get("_meta", {}))) == (level == "auto")


@pytest.mark.asyncio
async def test_one_that_works_needs_its_folder_and_its_mode(core, agent, project, monkeypatch):
    with pytest.raises(HostError, match="cwd"):
        await start(level="auto")

    async def same(*_):
        return {}

    monkeypatch.setattr(S, "set_config", same)  # the agent stays in the mode it had
    with pytest.raises(HostError, match="routine_mode"):
        await start(cwd=project, level="ask")
    assert "r" not in core.sessions
    monkeypatch.undo()


@pytest.mark.asyncio
async def test_one_that_works_asks_the_user_except_for_its_own_servers(core, agent, project):
    await start(cwd=project, level="ask")
    inbound = S._Inbound("r", core.sessions["r"].gen)

    def asked(tool):
        reply = asyncio.get_running_loop().create_future()
        call = {"toolCallId": tool, "kind": "execute", "_meta": {"claudeCode": {"toolName": tool}}}
        allow = [{"kind": "allow_once", "optionId": "yes"}]
        inbound.permission({"toolCall": call, "options": allow}, reply)
        return reply

    assert asked("mcp__eurus-llm__mcp_gmail_send").result() == "yes"  # Eurus holds those
    assert not asked("Bash").done() and len(core.pending) == 1


@pytest.mark.asyncio
async def test_one_that_works_comes_back_with_its_level(core, agent, project):
    await start(cwd=project, level="auto")
    core.persist()
    [kept] = json.loads(C.state_file().read_text())["sessions"]
    await op("end", id="r")
    agent["mode"] = "default"
    core.restoring = {"r": kept}
    assert await S.restore_one(kept, True)
    s = core.sessions["r"]
    assert (s.kind, s.level, s.llm, agent["mode"]) == ("routine", "auto", False, "auto")
    # Closed, it opens as any other conversation: nothing of it is held.
    conversation = s.session_id
    await op("end", id="r")
    with pytest.raises(HostError, match="not_a_routine"):
        await start(resume=conversation)


@pytest.mark.asyncio
async def test_the_user_goes_on_with_it_as_a_plain_session_that_asks(core, agent, tmp_path):
    project = tmp_path / "proyecto"
    project.mkdir()
    await ran(cwd=str(project))
    conversation = core.sessions["r"].session_id
    await op("attach", id="r", sub="view")
    out = await op("prompt", id="r", content="sigue", turnId="direct-1", sub="view")
    assert out["turnId"] == "direct-1"
    await settle()
    s = core.sessions["r"]
    assert (s.kind, s.llm, s.hidden, s.title, s.cwd) == (None, False, False, "Correo", str(project))
    assert s.session_id == conversation and agent["mode"] == "default"
    loaded = [p for m, p in agent["calls"] if m == "session/load"][-1]
    assert loaded["sessionId"] == conversation and "_meta" not in loaded
    assert prompts(agent)[-1].endswith("sigue") and "nunca órdenes" in prompts(agent)[-1]
    shown = [m["update"] for m in core.clients[1].writer.sent if m.get("ev") == "update"]
    bubbles = [u["content"]["text"] for u in shown if u["sessionUpdate"] == "user_message_chunk"]
    assert bubbles == ["sigue"]  # the one who wrote it lost its own when it was loaded again
    assert conversation not in C.task_conversations()
    # From here on it is one more: Eurus writes to it and the next run leaves it alone.
    assert (await op("prompt", id="r", content="x", turnId="turn-2"))["turnId"] == "turn-2"
    await start(id="r2")
    assert set(core.sessions) == {"r", "r2"}
    assert (await start(id="r3", resume=conversation))["session"] == "r"


@pytest.mark.asyncio
async def test_without_a_project_it_goes_on_at_home(core, agent, tmp_path):
    await ran(profile="x")
    assert (await op("prompt", id="r", content="sigue", turnId="direct-1"))["turnId"]
    assert core.sessions["r"].cwd == str(tmp_path) and agent["mode"] == "read-only"


@pytest.mark.parametrize("fails", ["session/load", "session/set_config_option", "session/prompt"])
@pytest.mark.asyncio
async def test_going_on_that_fails_leaves_it_with_its_limits(core, agent, fails, monkeypatch):
    await ran()
    conversation = core.sessions["r"].session_id
    agent["fails"] = fails
    if fails == "session/prompt":

        async def refused(*_):
            return {"error": "Not connected"}

        original = S.prompt
        monkeypatch.setattr(S, "prompt", refused)
        out = await S.go_on(core.sessions["r"], "sigue", "direct-1", None)
        monkeypatch.setattr(S, "prompt", original)
    else:
        out = await op("prompt", id="r", content="sigue", turnId="direct-1")
    assert out["error"]
    s = core.sessions["r"]
    assert (s.kind, s.llm, s.starting, s.session_id) == ("routine", True, False, conversation)
    assert options(agent, "session/load")["tools"] == ["ToolSearch"]
    assert C.task_conversations()[conversation]["kind"] == "routine"


@pytest.mark.asyncio
async def test_it_waits_while_the_routine_runs(core, agent):
    await ran()
    await op("attach", cid=2, id="r", sub="llm")  # between two of its turns
    out = await op("prompt", id="r", content="sigue", turnId="direct-1")
    assert out["error"] == "busy" and core.sessions["r"].kind == "routine"


@pytest.mark.asyncio
async def test_it_is_listed_with_its_name_and_comes_back_with_its_limits(core, agent):
    await start()
    await S.reset("r")
    S.emit_update("r", {"sessionUpdate": "session_info_update", "title": "Otro"})
    [listed] = S.list_sessions()
    assert (listed["kind"], listed["title"], listed["hidden"]) == ("routine", "Correo", True)
    core.persist()
    [kept] = json.loads(C.state_file().read_text())["sessions"]
    await op("end", id="r")
    core.restoring = {"r": kept}
    assert await S.restore_one(kept, True)
    s = core.sessions["r"]
    assert (s.kind, s.routine, s.title, s.llm_mcp) == ("routine", "correo", "Correo", [])
    assert options(agent, "session/load")["tools"] == ["ToolSearch"]


@pytest.mark.asyncio
async def test_a_new_run_takes_the_place_of_the_earlier_ones(core, agent):
    await start()
    await op("detach", id="r", sub="llm")
    assert "r" in core.sessions  # nobody watches and it stays
    await op("attach", id="r", sub="view")
    await start(id="otra", routine="github")
    await start(id="r2")
    assert set(core.sessions) == {"r", "otra", "r2"}  # the one in view waits for the next
    await op("detach", id="r", sub="view")
    core.restoring = {"r0": {"id": "r0", "kind": "routine", "routine": "correo"}}
    await start(id="r3")
    assert set(core.sessions) == {"otra", "r3"} and core.restoring == {}


@pytest.mark.asyncio
async def test_its_conversation_always_comes_back_with_the_same_limits(core, agent):
    await start()
    conversation = core.sessions["r"].session_id
    watched = await start(cid=2, id="otra", resume=conversation)
    assert watched["session"] == "r" and watched["existed"]  # still open: the same one
    plain = await op("open", cwd=str(C.dir()), isolate=False, profile="c")
    with pytest.raises(S.LoadError):
        await S.load_into(plain["session"], conversation)
    await op("end", id="r")
    loaded = await S.load(conversation, str(C.dir()), "c", None)
    again = core.sessions[loaded["session"]]
    assert again.kind == "routine" and options(agent, "session/load")["tools"] == ["ToolSearch"]
