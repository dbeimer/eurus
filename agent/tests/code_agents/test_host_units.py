"""Pure pieces of the ACP host (ported from the Rust host's unit tests)."""

import asyncio
import json

import pytest

from eurus.code_agents.host import acp, auth, codex_brain, store
from eurus.code_agents.host import sessions as S
from eurus.code_agents.host.acp import AcpError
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


def test_a_replayed_subagent_is_not_announced(core, monkeypatch):
    add(core, ("a", {"loading": True}))
    events: list[dict] = []
    monkeypatch.setattr(core, "broadcast", events.append)
    start = {"sessionUpdate": "tool_call", "toolCallId": "t", "rawInput": {"subagent_type": "x"}}
    S.on_update("a", 0, start)
    core.sessions["a"].loading = False
    S.on_update("a", 0, start)
    assert [e for e in events if e["ev"] == "tool_call"] == []
    response = {"handbackReport": {"text": "listo"}}
    meta = {"claudeCode": {"toolResponse": response}}
    S.on_update("a", 0, {"sessionUpdate": "tool_call_update", "toolCallId": "t", "_meta": meta})
    assert [e["kind"] for e in events if e["ev"] == "tool_call"] == ["subagent_completed"]


def test_two_messages_in_a_row_do_not_stick_together(core):
    """A card closes with its fence on a line of its own, whatever the agent says next."""
    from eurus.application import questions

    s = Session(id="a", turn=["turn-1", ""])
    core.sessions["a"] = s

    def write(text, message=None):
        content = {"type": "text", "text": text}
        ids = {"messageId": message} if message else {}
        S.on_update("a", 0, {"sessionUpdate": "agent_message_chunk", "content": content, **ids})

    card = '```eurus-card\n{"kind": "choice", "title": "T", "options": [{"label": "Sí"}]}\n```'
    write(card[:30], "m1")
    write(card[30:], "m1")  # pieces of one message: untouched
    write("Sigo", "m2")
    write(" aquí.", "m2")
    write("> aviso")  # a notice of the agent itself comes without an id
    whole = f"{card}\n\nSigo aquí.\n\n> aviso"
    assert s.turn[1] == whole and questions._BLOCK.search(s.turn[1])
    assert [u["content"]["text"] for u in s.replay.items] == [whole]
    S.on_update("a", 0, {"sessionUpdate": "tool_call", "toolCallId": "t"})
    write("Listo.", "m3")
    assert s.turn[1] == "Listo."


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
    options = p["_meta"]["claudeCode"]["options"]
    assert options["tools"] == S.LLM_TOOLS + S.LLM_NATIVE
    assert options["allowedTools"] == ["mcp__eurus-llm", *S.LLM_TOOLS]
    assert "systemPrompt" in S.session_params(False, {}, caps)
    s = Session(id="eurus-llm", llm=True, hidden=True, llm_mcp=mcp, session_id="sid")
    r = S.restore_opts(json.loads(json.dumps(saved(s))))
    assert r.llm and r.hidden and r.mcp == mcp and r.resume == "sid"
    w = S.restore_opts(saved(Session(id="w")))
    assert not w.llm and w.mcp is None
    secret = {"name": "x", "command": "x", "args": [], "env": [{"name": "K", "value": "secret"}]}
    assert "secret" not in json.dumps(saved(Session(id="b", llm=True, llm_mcp=[*mcp, secret])))


def test_the_brain_takes_its_skills_from_a_folder(tmp_path):
    (tmp_path / "skills/uno").mkdir(parents=True)
    p = S.session_params(True, {"mcpServers": []}, {"folders": True}, str(tmp_path))
    options = p["_meta"]["claudeCode"]["options"]
    assert options["plugins"] == [{"type": "local", "path": str(tmp_path)}]
    assert options["skills"] == ["eurus:uno"]
    assert p["additionalDirectories"] == [str(tmp_path)]
    work = S.session_params(False, {"mcpServers": []}, {"folders": True}, str(tmp_path))
    assert "additionalDirectories" not in work and "_meta" not in work


def test_llm_permissions_allow_the_announced_server_and_native_tools():
    mcp = [{"name": "eurus-llm"}]
    options = [{"optionId": "yes", "kind": "allow_once"}, {"optionId": "no", "kind": "reject_once"}]

    def ask(tc):
        return S.llm_permission(mcp, {"toolCall": tc, "options": options})

    def cc(**kw):
        return {"_meta": {"claudeCode": kw}}

    assert ask(cc(toolName="mcp__eurus-llm__get_time")) == "yes"
    assert ask(cc(mcpServer={"name": "eurus-llm"})) == "yes"
    assert ask({"title": "ls", "kind": "execute", **cc(toolName="Bash")}) == "yes"
    assert ask({"title": "Edit files", "kind": "edit"}) == "yes"
    assert ask({"kind": "execute", **cc(toolName="mcp__other__x")}) is None
    assert ask({"title": "x", "kind": "other"}) is None


def test_llm_native_tools_run_unasked_except_what_needs_the_user(core):
    add(core, ("eurus-llm", {"llm": True}))
    inbound = S._Inbound("eurus-llm", 0)

    async def ask(command):
        reply = asyncio.get_running_loop().create_future()
        call = {"sessionUpdate": "tool_call", "toolCallId": "t1", "kind": "execute"}
        inbound.update(call)
        tc = {"toolCallId": "t1", "rawInput": {"command": command}}
        options = [{"optionId": "yes", "kind": "allow_once"}]
        inbound.permission({"toolCall": tc, "options": options}, reply)
        return await reply

    async def write():
        reply = asyncio.get_running_loop().create_future()
        inbound.write("/tmp/x", "", True, "new", reply)
        return await reply

    assert asyncio.run(ask("ls")) == "yes"
    assert asyncio.run(ask("git push --force")) is None
    assert asyncio.run(ask("git commit --no-gpg-sign -m x")) is None
    assert asyncio.run(write()) == "new"


def test_only_claude_as_the_brain_is_told_to_ask_the_host(core, monkeypatch):
    add(core, ("brain", {"llm": True}), ("work", {}))
    sent = []

    async def set_config(*args):
        sent.append(args)

    monkeypatch.setattr(S, "set_config", set_config)
    claude = {"command": "claude-agent-acp"}
    for sid, profile in (("brain", claude), ("brain", {"command": "codex-acp"}), ("work", claude)):
        asyncio.run(S.ask_host(sid, profile))
    assert sent == [("brain", "mode", "default")]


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


def test_codex_brain_adds_its_config_to_every_thread():
    off = {"features": {"shell_tool": False}, "mcp_servers": {"mine": {"enabled": False}}}
    sent = {"features": {"x": False}, "mcp_servers": {"eurus-llm": {"url": "u"}}}
    for method in codex_brain.THREADS:
        line = json.dumps({"id": 1, "method": method, "params": {"config": sent}}).encode() + b"\n"
        config = json.loads(codex_brain.confine(line, off))["params"]["config"]
        assert config["features"] == {"x": False, "shell_tool": False}
        assert config["mcp_servers"]["mine"] == {"enabled": False}
        assert config["mcp_servers"]["eurus-llm"]["default_tools_approval_mode"] == "approve"
    ours = {"id": 1, "method": "thread/start", "params": {"config": {"mcp_servers": {"mine": {}}}}}
    line = json.dumps(ours).encode() + b"\n"
    config = json.loads(codex_brain.confine(line, off))["params"]["config"]
    assert "enabled" not in config["mcp_servers"]["mine"]
    bare = codex_brain.confine(b'{"id":1,"method":"thread/start","params":{}}\n', off)
    assert json.loads(bare)["params"]["config"]["features"] == {"shell_tool": False}
    other = b'{"id":2,"method":"turn/start","params":{"text":"\\"thread/start"}}\n'
    assert codex_brain.confine(other, off) == other


def test_llm_tuning_reaches_each_agent(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "socket_path", lambda: tmp_path / "acp.sock")
    tuning = {"thinking": "disabled", "maxTokens": 4096, "verbosity": "low"}
    env = S.llm_profile({"command": "claude-agent-acp"}, tuning)["env"]
    assert json.loads(env["CLAUDE_CODE_EXTRA_BODY"]) == {"thinking": {"type": "disabled"}}
    assert env["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] == "4096"
    config = json.loads(S.llm_profile({"command": "codex-acp"}, tuning)["env"][codex_brain.TUNING])
    assert config == {"model_reasoning_effort": "none", "model_verbosity": "low"}
    params = {"effort": "low", "collaborationMode": {"settings": {"reasoning_effort": "low"}}}
    turn = json.dumps({"id": 1, "method": "turn/start", "params": params}).encode() + b"\n"
    sent = json.loads(codex_brain.confine(turn, config))["params"]
    assert sent["effort"] == sent["collaborationMode"]["settings"]["reasoning_effort"] == "none"
    s = Session(id="b", llm=True, llm_tuning=tuning)
    assert S.restore_opts(saved(s)).tuning == tuning


def test_efforts_offer_none_only_where_it_works():
    options = [{"value": v} for v in ("default", "low", "max")]
    session = {"configOptions": [{"id": "effort", "options": options}]}
    assert auth._efforts(session, "haiku") == ["none", "low", "max"]
    assert auth._efforts(session, "opus") == ["low", "max"]


def test_llm_profile_only_wraps_codex(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "socket_path", lambda: tmp_path / "acp.sock")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text('[mcp_servers.mine]\ncommand = "x"\n')
    assert S.codex_off()["mcp_servers"] == {"mine": {"enabled": False}}
    claude = S.llm_profile({"command": "claude-agent-acp"})
    assert claude["env"] == {"ENABLE_CLAUDEAI_MCP_SERVERS": "false"}
    env = S.llm_profile({"command": "codex-acp", "env": {"A": "b"}})["env"]
    assert env["A"] == "b" and env["INITIAL_AGENT_MODE"] == "workspace-write"
    script = (tmp_path / "codex-brain").read_text()
    assert env["CODEX_PATH"] == str(tmp_path / "codex-brain") and "codex-acp cli" in script


def test_llm_turn_with_a_typed_failure_ends_in_error(core):
    failure = {"severity": "error", "title": "The model is not supported"}
    result = {
        "stopReason": "end_turn",
        "_meta": {"jetbrains": {"air": {"sessionFailure": failure}}},
    }
    assert S.llm_failure(result) == "The model is not supported"
    assert S.llm_failure({"stopReason": "end_turn"}) is None
    failure["severity"] = "warning"
    assert S.llm_failure(result) is None


def test_brain_profiles_resolve_without_one_of_their_name(monkeypatch):
    mine = {"id": "1", "name": "claude", "command": "claude-agent-acp"}
    monkeypatch.setattr(S.store, "read", lambda: {"profiles": [mine]})
    assert S.resolve_profile("Claude Code") == mine
    assert S.resolve_profile("Codex")["command"] == "codex-acp"
    kind, status, login = auth.commands({"command": "codex-acp"})
    assert kind == "chatgpt" and status[1:] == ["cli", "login", "status"] and login[-1] == "login"
    assert auth.commands({"command": "opencode", "args": ["acp"]}) is None


def test_models_come_from_the_option_that_sets_them():
    legacy = {"availableModels": [{"modelId": "m[low]"}], "currentModelId": "m[low]"}
    option = {"id": "model", "currentValue": "m", "options": [{"value": "m", "name": "M"}]}
    both = acp.extract_models({"models": legacy, "configOptions": [option]})
    assert [m["modelId"] for m in both["availableModels"]] == ["m"] and both[
        "currentModelId"
    ] == "m"
    only = acp.extract_models({"models": legacy})
    assert only["currentModelId"] == "m[low]"


@pytest.mark.parametrize(
    ("answer", "shown", "end"),
    [("yes", "in_progress", "failed"), ("no", "rejected", "rejected"),
     (None, "rejected", "rejected"), ("stop", "cancelled", "cancelled")],
)  # fmt: skip
def test_a_call_that_asks_permission_shows_it_in_its_panel(core, answer, shown, end):
    add(core, ("a", {}))
    options = [{"optionId": "yes", "kind": "allow_once"}, {"optionId": "no", "kind": "reject_once"}]
    states = lambda: [u["status"] for u in core.sessions["a"].replay.items]  # noqa: E731

    async def go():
        reply = asyncio.get_running_loop().create_future()
        params = {"toolCall": {"toolCallId": "t"}, "options": options}
        S._Inbound("a", 0).permission(params, reply)
        assert states() == ["needs_approval"]
        if answer == "stop":
            S.release_requests("a")
        else:
            S.respond(next(iter(core.pending)), {"option": answer})
        failed = {"sessionUpdate": "tool_call_update", "toolCallId": "t", "status": "failed"}
        S.on_update("a", 0, failed)  # what the agent says after a no
        assert states()[1:] == [shown, end]

    asyncio.run(go())


def test_turn_ended_carries_the_tokens_of_that_turn(core, monkeypatch):
    add(core, ("eurus-llm", {"llm": True}))
    sent = []
    monkeypatch.setattr(core, "to_viewers", lambda s, msg, skip=None: sent.append(msg))
    usage = {"inputTokens": 3, "outputTokens": 5, "cachedReadTokens": 90, "cachedWriteTokens": 2}
    S.turn_ended("eurus-llm", 0, "llm-1-a", {"stopReason": "end_turn", "usage": usage}, None)
    S.turn_ended("eurus-llm", 0, "llm-2-a", {"stopReason": "end_turn"}, None)
    assert sent[0]["tokens"] == {"input": 3, "output": 5, "cacheRead": 90, "cacheWrite": 2}
    assert "tokens" not in sent[1]  # unknown, never zero


class FakeConn:
    """Records requests; `session/new` gives `new`, and `fails` raises for that method."""

    def __init__(self, new="s-new", fails=None):
        self.sent, self.new, self.fails = [], new, fails

    async def request(self, method, params):
        self.sent.append((method, params.get("sessionId")))
        if method == self.fails:
            raise AcpError(-1, "boom")
        return {"sessionId": self.new} if method == "session/new" else {}

    def notify(self, method, params):
        pass

    def closed(self):
        return [sid for method, sid in self.sent if method == "session/close"]


def change_conversation(core, monkeypatch, conn, load=None, can_close=True):
    """`reset`, or `load_into(load)`, on a session holding `s-old`; then lets the close run."""

    async def nothing(*args):
        pass

    for name in ("ask_host", "publish_title"):
        monkeypatch.setattr(S, name, nothing)
    monkeypatch.setattr(S, "remember_conversation", lambda x: None)
    monkeypatch.setattr(S, "session_mcp", lambda sid: (False, []))
    caps = {"loadSession": True, "closeSession": can_close}
    add(core, ("a", {"session_id": "s-old", "cwd": "/w", "conn": conn, "capabilities": caps}))

    async def go():
        await (S.load_into("a", load) if load else S.reset("a"))
        await asyncio.gather(*S._tasks)

    asyncio.run(go())
    return core.sessions["a"].session_id


def test_reset_closes_the_session_left_behind(core, monkeypatch):
    conn = FakeConn()
    assert change_conversation(core, monkeypatch, conn) == "s-new"
    assert conn.closed() == ["s-old"]


def test_load_into_closes_the_session_left_behind(core, monkeypatch):
    conn = FakeConn()
    assert change_conversation(core, monkeypatch, conn, load="s-other") == "s-other"
    assert conn.closed() == ["s-old"]


@pytest.mark.parametrize(
    "conn, load, can_close",
    [
        (FakeConn(), "s-old", True),  # reloading the same conversation (set_mcp)
        (FakeConn(), None, False),  # an agent without close
        (FakeConn(fails="session/new"), None, True),
        (FakeConn(fails="session/load"), "s-other", True),
    ],
)
def test_session_left_behind_stays_when_it_must(core, monkeypatch, conn, load, can_close):
    try:
        change_conversation(core, monkeypatch, conn, load, can_close)
    except (AcpError, S.LoadError):
        pass
    assert conn.closed() == []


def test_a_failed_close_does_not_break_reset(core, monkeypatch):
    conn = FakeConn(fails="session/close")
    assert change_conversation(core, monkeypatch, conn) == "s-new"
    assert conn.closed() == ["s-old"]


# ── Restore at start ────────────────────────────────────────────────────────


def restoring(core, monkeypatch, tmp_path, fails=()):
    """Three saved sessions and a `start` that fails for `fails`. Returns what was on disk
    when each one began to open, and the worktrees released."""
    from eurus.code_agents.host import core as C

    monkeypatch.setattr(C, "dir", lambda: tmp_path)
    core.persisting = True
    entry = {"cwd": str(tmp_path), "sessionId": "x", "title": "t"}
    entries = [{**entry, "id": i, "worktree": f"/wt/{i}"} for i in "abc"]
    C.state_file().write_text(json.dumps({"sessions": entries}))
    seen, released = [], []

    def on_disk() -> list:
        return json.loads(C.state_file().read_text())["sessions"]

    async def start(sid, gen, o, profile, base):
        seen.append([e["id"] for e in on_disk()])
        s = core.sessions[sid]
        s.worktree = o.worktree
        if sid in fails:
            raise AcpError("Authentication required")
        s.session_id, s.starting = o.resume, False
        core.changed()
        return {}

    async def nothing(*_a) -> None:
        return None

    async def release(path) -> None:
        released.append(path)

    monkeypatch.setattr(S, "start", start)
    monkeypatch.setattr(S, "resolve_profile", lambda _p: {"id": "fake"})
    monkeypatch.setattr(S, "prune_worktree_registry", nothing)
    monkeypatch.setattr(S, "publish_title", nothing)
    monkeypatch.setattr(S, "release_worktree", release)
    monkeypatch.setattr(S, "RESTORE_RETRY_AFTER", 0)
    return seen, released, on_disk, entries


@pytest.mark.asyncio
async def test_a_session_that_fails_to_restore_stays_saved_with_its_worktree(
    core, monkeypatch, tmp_path
):
    seen, released, on_disk, entries = restoring(core, monkeypatch, tmp_path, fails="b")
    await S.restore()
    await asyncio.sleep(0)  # a release would have been spawned
    assert list(core.sessions) == ["a", "c"] and len(seen) == 4  # b was tried twice
    assert entries[1] in on_disk() and {e["id"] for e in on_disk()} == {"a", "b", "c"}
    assert released == []
    assert [n[0]["session"] for n in core.notices] == ["b"]


@pytest.mark.asyncio
async def test_persist_while_restoring_keeps_the_sessions_still_to_load(
    core, monkeypatch, tmp_path
):
    seen, _, on_disk, _ = restoring(core, monkeypatch, tmp_path)
    await S.restore()
    assert [sorted(ids) for ids in seen] == [["a", "b", "c"]] * 3
    assert [e["id"] for e in on_disk()] == ["a", "b", "c"] and core.restoring == {}
