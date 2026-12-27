"""Pure pieces of the ACP host (ported from the Rust host's unit tests)."""

import asyncio
import json

import pytest

from eurus.code_agents.host import acp, store
from eurus.code_agents.host import sessions as S
from eurus.code_agents.host.core import Core, Session, saved


@pytest.fixture
def core(monkeypatch):
    c = Core()
    c.persisting = False
    monkeypatch.setattr(S, "CORE", c)
    return c


def add(c: Core, *items) -> None:
    for sid, kw in items:
        c.sessions[sid] = Session(id=sid, **kw)
        c.order.append(sid)


def test_subagent_start_and_report_once():
    s = Session(id="a")
    start = {"toolCallId": "t", "rawInput": {"subagent_type": "explorer"}}
    assert S.subagent_event(s, start)["kind"] == "subagent_started"
    assert S.subagent_event(s, start) is None
    report = {"handbackReport": {"text": "listo"}}
    done = {"toolCallId": "t", "_meta": {"claudeCode": {"toolResponse": report}}}
    ev = S.subagent_event(s, done)
    assert (ev["kind"], ev["report"], ev["title"]) == ("subagent_completed", "listo", "explorer")
    assert S.subagent_event(s, done) is None


def test_target_prefers_active_then_default_then_newest(core):
    add(core, ("a", {}), ("b", {"default": True}), ("c", {}))
    assert S.target(None) == "b"
    core.active = "c"
    assert S.target(None) == "c"
    assert S.target("zz") is None


def test_llm_session_is_never_the_default_target_nor_listed(core):
    add(core, ("work", {}), ("eurus-llm", {"llm": True}))
    assert S.target(None) == "work"
    core.active = "eurus-llm"
    assert S.target(None) == "work"
    assert S.target("eurus-llm") == "eurus-llm"
    assert len(S.list_sessions()) == 1
    del core.sessions["work"]
    core.order.remove("work")
    assert S.target(None) is None and S.list_sessions() == []


def test_llm_open_params_and_restore():
    mcp = [{"type": "http", "name": "eurus-llm", "url": "http://127.0.0.1:1/mcp", "headers": []}]
    o = S.OpenOpts.from_msg({"id": "eurus-llm", "llm": True, "mcpServers": mcp})
    assert o.llm and o.mcp == mcp
    caps = {"systemPrompt": True}
    p = S.session_params(True, {"cwd": "/x", "mcpServers": mcp}, caps)
    assert "systemPrompt" not in p and p["mcpServers"] == mcp
    assert p["_meta"]["disableBuiltInTools"] is True
    assert p["_meta"]["claudeCode"]["options"]["allowedTools"][0] == "mcp__eurus-llm"
    assert "systemPrompt" in S.session_params(False, {}, caps)
    s = Session(id="eurus-llm", llm=True, hidden=True, llm_mcp=mcp, session_id="sid")
    r = S.restore_opts(json.loads(json.dumps(saved(s))))
    assert r.llm and r.hidden and r.mcp == mcp and r.resume == "sid"
    w = S.restore_opts(saved(Session(id="w")))
    assert not w.llm and w.mcp is None


def test_llm_permissions_allow_only_the_announced_server():
    mcp = [{"name": "eurus-llm"}]
    options = [{"optionId": "yes", "kind": "allow_once"}, {"optionId": "no", "kind": "reject_once"}]

    def ask(tc):
        return S.llm_permission(mcp, {"toolCall": tc, "options": options})

    def cc(**kw):
        return {"_meta": {"claudeCode": kw}}

    assert ask(cc(toolName="mcp__eurus-llm__get_time")) == "yes"
    assert ask(cc(mcpServer={"name": "eurus-llm"})) == "yes"
    assert ask({"title": "Bash", **cc(toolName="Bash")}) is None
    assert ask(cc(toolName="mcp__other__x")) is None
    assert ask({"title": "Write /tmp/x"}) is None


def test_llm_turns_post_no_notice(core):
    add(core, ("work", {}), ("eurus-llm", {"llm": True}))
    assert S.is_llm("llm-1-a") and not S.is_llm("turn-1")
    assert S.is_direct("direct-1-a") and S.is_flow("flow-x")
    S.turn_ended("eurus-llm", 0, "llm-1-a", {"stopReason": "end_turn"}, None)
    assert core.notices == []
    S.turn_ended("work", 0, "turn-1", {"stopReason": "end_turn"}, None)
    assert len(core.notices) == 1


def test_instructions_ride_session_params_only_when_supported():
    caps = acp.capabilities({"agentCapabilities": {"sessionCapabilities": {"systemPrompt": {}}}})
    p = acp.session_params({"cwd": "/x"}, caps)
    assert p["systemPrompt"]["content"][0]["text"] == acp.EURUS_INSTRUCTIONS
    assert "systemPrompt" not in acp.session_params({"cwd": "/x"}, acp.capabilities({}))


def test_models_from_config_option_or_legacy():
    options = [{"value": "a"}, {"value": "b", "name": "B"}]
    s = {"configOptions": [{"id": "model", "currentValue": "b", "options": options}]}
    assert acp.model_option_id(s) == "model"
    m = acp.extract_models(s)
    assert m["currentModelId"] == "b" and m["availableModels"][0]["name"] == "a"
    legacy = {"models": {"currentModelId": "x", "availableModels": [{"modelId": "x"}]}}
    assert acp.state_from(legacy)["models"]["currentModelId"] == "x"
    assert acp.state_from({}) is None


def test_replay_merges_chunks():
    r = acp.Replay()

    def chunk(t):
        return {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": t}}

    first = chunk("Hel")
    r.record(first)
    r.record(chunk("lo"))
    r.record({"sessionUpdate": "fs_read", "path": "/a", "content": "big"})
    r.record(chunk("!"))
    assert len(r.items) == 3
    assert r.items[0]["content"]["text"] == "Hello" and first["content"]["text"] == "Hel"
    assert r.items[1]["content"] == ""


def test_mcp_list_has_user_servers_only_when_enabled():
    settings = {
        "mcpServers": {
            "web": {"type": "http", "url": "http://x", "headers": {"A": "1"}, "codeAgents": True},
            "off": {"command": "x", "disabled": True, "codeAgents": True},
            "only_eurus": {"command": "x"},
            "local": {"command": "npx", "args": ["y"], "env": {"K": "V"}, "codeAgents": True},
        }
    }
    listed = {s["name"]: s for s in acp.mcp_servers(settings)}
    assert set(listed) == {"web", "local"}
    assert listed["web"]["headers"] == [{"name": "A", "value": "1"}]
    assert listed["local"]["env"] == [{"name": "K", "value": "V"}]


def test_last_turns_newest_first(tmp_path):
    project = store.project_dir("/Users/x/my.app", tmp_path)
    assert project.name == "-Users-x-my-app"
    project.mkdir()
    lines = [
        {"type": "user", "message": {"content": "first question"}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "answer one"}]},
         "timestamp": "t1"},
        {"type": "user", "message": {"content": [{"type": "tool_result"}]}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "more one"}]}},
        {"type": "user", "message": {"content": "second"}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "answer two"}]},
         "timestamp": "t2"},
    ]  # fmt: skip
    (project / "abc.jsonl").write_text("\n".join(json.dumps(x) for x in lines))
    found = store.find_transcript(None, ["/Users/x/my.app"], tmp_path)
    out = store.read_last_turns(found, 2)
    assert out["title"] == "first question"
    assert [t["text"] for t in out["turns"]] == ["answer two", "answer one\nmore one"]
    assert store.has_reader({"name": "Claude Code"}) and not store.has_reader({"name": "x"})


@pytest.mark.asyncio
async def test_failed_auth_restart_ends_the_turn_instead_of_leaving_it_busy(core, monkeypatch):
    add(core, ("work", {"busy": True, "turn": ["turn-1", ""]}))

    class Stale:
        async def request(self, method, params):
            raise acp.AcpError("Authentication required")

    async def respawn(sid, gen):
        core.sessions[sid].gen = 7  # respawn moves the session to a new gen, then fails
        raise S.HostError("Not connected")

    monkeypatch.setattr(S, "respawn", respawn)
    await S._run_turn("work", 0, "turn-1", Stale(), {})
    s = core.sessions["work"]
    assert not s.busy and s.failed


def test_profile_null_string_means_the_active_profile(monkeypatch):
    monkeypatch.setattr(store, "active_profile", lambda: {"name": "claude"})
    assert S.resolve_profile("null") == {"name": "claude"}


def test_turn_of_another_client_is_followed_and_blocks_prompts(core, monkeypatch, tmp_path):
    """Another client (Warp) writes the transcript: working, its updates reach the viewers,
    prompts refused, and at its end our agent loads the session again."""
    folder = store.project_dir("/w", tmp_path)
    folder.mkdir()
    f = folder / "agent-1.jsonl"
    f.write_text('{"type":"user","message":{"content":"antes"}}\n')
    monkeypatch.setattr(store, "claude_root", lambda: tmp_path)
    sent, spawned = [], []
    monkeypatch.setattr(core, "to_viewers", lambda s, msg, skip=None: sent.append(msg["update"]))
    monkeypatch.setattr(S, "_spawn", lambda coro: (spawned.append(coro), coro.close()))
    add(core, ("a", {"cwd": "/w", "session_id": "agent-1", "conn": object(),
                     "profile": {"name": "Claude Code"}}))  # fmt: skip
    S.watch_tick(0)  # finds the file: what was there came with the load
    assert core.sessions["a"].external is False

    def write(*lines):
        with f.open("a") as fh:
            fh.write("".join(json.dumps(x) + "\n" for x in lines))

    write({"type": "user", "message": {"content": "arregla el orbe"}},
          {"type": "assistant", "message": {"content": [
              {"type": "text", "text": "Voy"},
              {"type": "tool_use", "id": "t1", "name": "Edit", "input": {}}]}})  # fmt: skip
    S.watch_tick(1)
    s = core.sessions["a"]
    assert s.external and S.list_sessions()[0]["state"] == "working"
    kinds = [u["sessionUpdate"] for u in sent]
    assert kinds == ["user_message_chunk", "agent_message_chunk", "tool_call"]
    assert asyncio.run(S.prompt("a", "hola", None, None, None))["external"] is True

    write({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1"}]}},
          {"type": "system", "subtype": "turn_duration"})  # fmt: skip
    S.watch_tick(2)
    assert sent[-1]["status"] == "completed"
    assert s.external is False and s.starting is True and len(spawned) == 1


def test_own_turn_writes_are_not_another_client(core, monkeypatch, tmp_path):
    folder = store.project_dir("/w", tmp_path)
    folder.mkdir()
    f = folder / "agent-1.jsonl"
    f.write_text("")
    monkeypatch.setattr(store, "claude_root", lambda: tmp_path)
    add(core, ("a", {"cwd": "/w", "session_id": "agent-1", "conn": object(),
                     "profile": {"name": "Claude Code"}, "busy": True}))  # fmt: skip
    S.watch_tick(0)
    f.write_text('{"type":"assistant","message":{"content":"mío"}}\n')
    S.watch_tick(1)
    core.sessions["a"].busy = False
    S.watch_tick(2)  # within the grace after our own turn
    assert core.sessions["a"].external is False


def test_unsigned_commits_and_force_pushes_are_caught():
    def cmd(c):
        return S.command_of({"toolCall": {"rawInput": {"command": c}}})

    for c in ("git commit --no-gpg-sign -m x", "git -c commit.gpgsign=false commit -m x"):
        assert S.UNSIGNED_COMMIT.search(cmd(c)), c
    assert not S.UNSIGNED_COMMIT.search(cmd("git commit -S -m x"))
    for c in (
        "git push --force",
        "git push -f origin main",
        "git push --force-with-lease",
        "git -C repo push origin +main",
    ):
        assert S.FORCE_PUSH.search(cmd(c)), c
    for c in ("git push origin main", "git push -u origin feat-x", "git fetch -f"):
        assert not S.FORCE_PUSH.search(cmd(c)), c


@pytest.mark.asyncio
async def test_dead_panel_keeps_its_agent_session_and_loads_by_panel_id(core, monkeypatch):
    add(core, ("acp-1", {"session_id": "uuid-1", "conn": object(), "cwd": "/p"}))
    S._Inbound("acp-1", 0).exited("killed")
    s = core.sessions["acp-1"]
    assert s.failed and s.conn is None and saved(s)["sessionId"] == "uuid-1"

    async def respawn(sid, gen):
        assert core.sessions[sid].session_id == "uuid-1"
        core.sessions[sid].conn = object()
        return gen, core.sessions[sid].conn

    monkeypatch.setattr(S, "respawn", respawn)
    out = await S.load("acp-1", None, None, None)
    assert out == {"success": True, "session": "acp-1", "cwd": "/p"} and not s.failed


@pytest.mark.asyncio
async def test_load_checks_the_history_and_finds_a_lost_id_by_title(core, monkeypatch):
    add(
        core,
        ("asker", {"session_id": "u0", "conn": object(), "capabilities": {"listSessions": True}}),
        ("acp-2", {"cwd": "/p", "title": "Revisión", "failed": True}),
    )
    listed = [{"sessionId": "u2", "cwd": "/p", "title": "Revisión"}]

    async def agent_sessions(sid, cwd):
        return listed

    async def respawn(sid, gen):
        core.sessions[sid].conn = object()
        return gen, core.sessions[sid].conn

    monkeypatch.setattr(S, "agent_sessions", agent_sessions)
    monkeypatch.setattr(S, "respawn", respawn)
    out = await S.load("bogus", "/p", None, None)
    assert out == {"success": False, "error": "session_not_found"}
    out = await S.load("acp-2", None, None, None)
    assert out["success"] and core.sessions["acp-2"].session_id == "u2"


@pytest.mark.asyncio
async def test_prompt_to_a_dead_panel_reopens_it_first(core, monkeypatch):
    add(core, ("acp-3", {"session_id": "u3", "cwd": "/p", "failed": True}))

    class Live:
        async def request(self, method, params):
            return {"stopReason": "end_turn"}

    async def respawn(sid, gen):
        core.sessions[sid].conn = Live()
        return gen, core.sessions[sid].conn

    monkeypatch.setattr(S, "respawn", respawn)
    out = await S.prompt("acp-3", "hola", "t1", None, None)
    assert "error" not in out


def test_last_turns_of_a_starting_session_is_not_another_one(core):
    add(core, ("s1", {"cwd": "/tmp/repo"}))  # no agent session yet
    assert asyncio.run(S.last_turns({"id": "s1"})) == {"success": False, "error": "not_found"}
