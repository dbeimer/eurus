"""`acp_session(action, session?)`: one tool for the session actions that need only its id."""

import json

import pytest

from eurus.tools import acp_tool


@pytest.mark.asyncio
async def test_each_action_reaches_its_operation(monkeypatch):
    calls = []

    async def call_checked(_client, method, args):
        calls.append((method, args))
        return {"success": True}

    monkeypatch.setattr(acp_tool.ops, "call_checked", call_checked)
    monkeypatch.setattr(acp_tool.client, "get", lambda: None)
    tool = next(t for t in acp_tool.acp_tools() if t.info.name == "acp_session")
    await tool(raw_arguments={"action": "list", "session": "x"})
    await tool(raw_arguments={"action": "options"})
    await tool(raw_arguments={"action": "end", "session": "acp-1"})
    out = json.loads(await tool(raw_arguments={"action": "end"}))
    assert out == {"success": False, "error": "session_required"}
    assert calls == [
        ("listAcpSessions", {}),
        ("getAcpOptions", {}),
        ("endAcp", {"session": "acp-1"}),
    ]
