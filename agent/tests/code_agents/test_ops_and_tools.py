import json

import pytest

from eurus.code_agents import client, ops
from eurus.tools import acp_tool


class FakeCore:
    def __init__(self, answers):
        self.answers, self.calls = answers, []

    async def call(self, op, timeout=30, **args):
        self.calls.append((op, args))
        answer = self.answers[op]
        if isinstance(answer, Exception):
            raise answer
        return answer(args) if callable(answer) else answer


@pytest.mark.asyncio
async def test_send_event_mode_and_busy():
    core = FakeCore({"prompt": {"session": "a", "turnId": "turn-1"}})
    sent = await ops.call(
        core, "sendToAcp", {"message": "hola", "session": "a", "turnId": "flow-x"}
    )
    assert sent == {"success": True, "session": "a", "turnId": "turn-1", "ok": True}
    assert core.calls == [("prompt", {"content": "hola", "id": "a", "turnId": "flow-x"})]
    core.answers["prompt"] = {"session": "a", "error": "busy"}
    busy = await ops.call(core, "sendToAcp", {"message": "x"})
    assert core.calls[-1][1]["turnId"].startswith("turn-")  # Eurus's own: never `direct-`
    assert busy["success"] is False and busy["code"] == "busy"


@pytest.mark.asyncio
async def test_send_inline_waits_and_reports_timeout():
    core = FakeCore({"prompt": {"session": "a", "turnId": "t", "timeout": True}})
    r = await ops.call(core, "sendToAcp", {"message": "q", "waitForResponse": True})
    assert r["success"] and r["timeout"] and r["turnId"] == "t"
    assert core.calls[0][1]["wait"] == ops.VOICE_WAIT


@pytest.mark.asyncio
async def test_create_maps_core_errors_and_result():
    core = FakeCore({"open": RuntimeError("worktree_failed: not a repo")})
    r = await ops.call(core, "createAcpSession", {"cwd": "/x"})
    assert (r["error"], r["detail"], r["code"]) == (
        "worktree_failed",
        "not a repo",
        "worktree_failed",
    )
    core.answers["open"] = {"session": "s", "cwd": "/w", "isolated": True, "branch": "eurus/s"}
    r = await ops.call(core, "createAcpSession", {"cwd": "/x", "isolate": False, "message": "m"})
    assert r["success"] and r["branch"] == "eurus/s" and r["ok"]
    assert core.calls[-1][1] == {"cwd": "/x", "message": "m", "isolate": False}


@pytest.mark.asyncio
async def test_missing_core_and_gone_session():
    core = FakeCore(
        {"list": ConnectionError("no core"), "cancel": RuntimeError("Session not found")}
    )
    r = await ops.call(core, "listAcpSessions", {})
    assert r["ok"] is False and r["code"] == "core_unavailable"
    r = await ops.call(core, "cancelAcp", {"session": "zz"})
    assert r["code"] == "state_gone"


@pytest.mark.asyncio
async def test_tools_call_the_core_and_bound_each_reply():
    long = "x" * 5000
    core = FakeCore({"last_turns": {"success": True, "turns": [{"text": long}, {"text": "hi"}]}})
    client.reset_for_tests(core)
    tools = {t.id: t for t in acp_tool.acp_tools()}
    assert set(tools) == set(acp_tool.NAMES)
    result = json.loads(await tools["acp_read_last_turns"](raw_arguments={"cwd": "/p"}))
    first, second = result["turns"]
    assert "[ref r" in first["text"] and len(first["text"]) < 2000 and second["text"] == "hi"
    assert core.calls == [("last_turns", {"cwd": "/p"})]


@pytest.mark.asyncio
async def test_wrong_id_with_open_sessions_is_not_state_gone():
    core = FakeCore(
        {
            "prompt": RuntimeError("Session not found"),
            "list": {"sessions": [{"session": "acp-46", "title": "demo", "busy": True}]},
        }
    )
    r = await ops.call_checked(core, "sendToAcp", {"message": "x", "session": "acp-45"})
    assert r["code"] == "session_not_found" and r["openSessions"][0]["session"] == "acp-46"
    core.answers["list"] = {"sessions": []}
    gone = await ops.call_checked(core, "sendToAcp", {"message": "x", "session": "acp-45"})
    assert gone["code"] == "state_gone"


@pytest.mark.asyncio
async def test_end_session_calls_core_end():
    core = FakeCore({"end": {"ok": True}})
    r = await ops.call(core, "endAcp", {"session": "acp-46"})
    assert r["success"] and core.calls == [("end", {"id": "acp-46"})]


@pytest.mark.asyncio
async def test_a_tool_is_listed_as_running_only_while_it_runs():
    during = []
    core = FakeCore({"open": lambda args: during.extend(acp_tool.RUNNING.values()) or {}})
    client.reset_for_tests(core)
    tool = next(t for t in acp_tool.acp_tools() if t.id == "acp_create_session")
    await tool({"cwd": "/m"})
    assert during == [("acp_create_session", {"cwd": "/m"})] and not acp_tool.RUNNING
