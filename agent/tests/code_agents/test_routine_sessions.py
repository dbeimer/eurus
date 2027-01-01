"""Routine sessions in the host: nothing of the agent's own, only to be watched, gone with the
last one watching."""

import asyncio
import json

import pytest

from eurus.code_agents.host import core as C
from eurus.code_agents.host import server
from eurus.code_agents.host import sessions as S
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
    seen = {"profiles": [], "calls": [], "killed": 0}

    class FakeConn:
        async def request(self, method, params):
            seen["calls"].append((method, params))
            if method == "initialize":
                return {
                    "agentCapabilities": {"loadSession": True, "mcpCapabilities": {"http": True}}
                }
            return {"sessionId": f"conv-{len(seen['calls'])}"}

        def kill(self):
            seen["killed"] += 1

        def notify(self, *_):
            pass

    async def spawn(profile, cwd, on):
        seen["profiles"].append(profile)
        return FakeConn()

    monkeypatch.setattr(S.Conn, "spawn", spawn)
    return seen


def op(name, cid=1, **args):
    return server.handle(cid, name, args)


def start(cid=1, **args):
    asked = {"id": "r", "llm": True, "kind": "routine", "title": "Correo", "mcpServers": MCP}
    return op("open", cid, **{**asked, "profile": "c", **args})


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
async def test_it_is_only_to_be_watched(core, agent):
    await start()
    for turn in (None, "direct-1", "turn-1", "flow-1"):
        out = await op("prompt", id="r", content="haz otra cosa", turnId=turn)
        assert out["error"] == "routine_session"
    assert (await op("prompt", id="r", content="x", turnId="llm-1"))["turnId"] == "llm-1"
    assert S.target(None) is None  # nor does a message without a session land here


@pytest.mark.asyncio
async def test_it_is_listed_with_its_name_and_never_restored(core, agent):
    await start()
    await S.reset("r")
    S.emit_update("r", {"sessionUpdate": "session_info_update", "title": "Otro"})
    [listed] = S.list_sessions()
    assert (listed["kind"], listed["title"], listed["hidden"]) == ("routine", "Correo", True)
    core.persist()
    assert json.loads(C.state_file().read_text())["sessions"] == []


@pytest.mark.asyncio
async def test_it_closes_when_nobody_watches(core, agent):
    await start()
    await op("attach", id="r", sub="llm")
    await op("attach", cid=2, id="r", sub="view")
    await op("detach", id="r", sub="llm")  # the routine ended, the user is still looking
    assert "r" in core.sessions
    await op("detach", cid=2, id="r", sub="view")
    assert "r" not in core.sessions and agent["killed"] == 1


@pytest.mark.asyncio
async def test_a_client_that_goes_away_leaves_no_session_behind(core, agent):
    reader = asyncio.StreamReader()
    reader.feed_data(json.dumps({"req": 1, "op": "open", "id": "r", "kind": "routine",
                                 "profile": "c", "mcpServers": MCP}).encode() + b"\n")  # fmt: skip
    served = asyncio.create_task(server.serve_client(reader, Writer()))
    while "r" not in core.sessions or core.sessions["r"].starting:
        await asyncio.sleep(0)
    reader.feed_eof()
    await served
    await asyncio.gather(*server._tasks)
    assert "r" not in core.sessions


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
