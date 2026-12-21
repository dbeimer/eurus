import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from eurus.adapters.livekit.mcp_manage import McpManageHook


def runtime(status="ready"):
    events = []

    async def emit(kind, payload, conversation_id=None):
        events.append((kind, payload))

    mcp = SimpleNamespace(
        tools=["tool"],
        status={"github": "ready"},
        catalog={("github", "a"): 1, ("github", "b"): 2},
        add_server=AsyncMock(return_value=status),
        remove_server=AsyncMock(),
    )
    agent = SimpleNamespace(mcp_tools=[], rebuild=AsyncMock())
    rt = SimpleNamespace(
        mcp=mcp, agent=agent, bus=SimpleNamespace(emit=emit), state=SimpleNamespace()
    )
    return rt, events


@pytest.mark.asyncio
async def test_agent_servers_are_read_only_and_add_gets_their_ids():
    rt, events = runtime()
    hook = McpManageHook(rt, {"github"})
    for action in ("remove", "enable", "disable"):
        reply = json.loads(await hook.before(f"client_mcp_{action}", {"id": "github"}))
        assert reply["code"] == "readonly" and "config.yaml" in reply["error"]
    assert events[-1][1]["origin"] == "agent"
    args = await hook.before("client_mcp_add", {"id": "x", "type": "stdio", "command": "c"})
    assert args["agentIds"] == ["github"]
    assert await hook.before("client_mcp_enable", {"id": "mine"}) == {"id": "mine"}


@pytest.mark.asyncio
async def test_enable_applies_the_entry_and_hides_it_from_the_model():
    rt, events = runtime()
    hook = McpManageHook(rt, set())
    entry = {"id": "echo", "command": "python", "args": ["e.py"], "env": {"TOKEN": "s3cret"}}
    raw = json.dumps({"ok": True, "id": "echo", "tools": ["echo"], "apply": {"add": entry}})
    out = await hook.after("client_mcp_enable", {"id": "echo"}, raw, AsyncMock())
    assert "apply" not in out and "s3cret" not in out
    config = rt.mcp.add_server.await_args.args[0]
    assert config.id == "echo" and config.command == "python"
    assert rt.agent.mcp_tools == ["tool"]
    rt.agent.rebuild.assert_awaited_once()
    assert events[-1][1] == {
        "server": "echo",
        "stage": "manage",
        "action": "enable",
        "origin": "app",
        "code": "ok",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("status, undone_in_app", [("unavailable", True), ("timeout", False)])
async def test_failed_enable_is_undone_in_the_session_and_the_app(status, undone_in_app):
    rt, _ = runtime(status=status)
    call = AsyncMock()
    entry = {"id": "echo", "command": "python"}
    raw = json.dumps({"ok": True, "apply": {"add": entry}})
    out = json.loads(
        await McpManageHook(rt, set()).after("client_mcp_enable", {"id": "echo"}, raw, call)
    )
    assert out["ok"] is False and out["code"] == status
    rt.mcp.remove_server.assert_awaited_once_with("echo")
    # A timeout may be passing: the app keeps it for the next session.
    assert call.await_args_list == ([((("mcpDisable", {"id": "echo"})),)] if undone_in_app else [])


@pytest.mark.asyncio
async def test_apply_that_is_not_a_dict_is_ignored():
    rt, _ = runtime()
    raw = json.dumps({"ok": True, "apply": ["remove", "x"]})
    out = json.loads(
        await McpManageHook(rt, set()).after("client_mcp_enable", {"id": "x"}, raw, AsyncMock())
    )
    assert out["ok"] is True
    rt.mcp.remove_server.assert_not_awaited()


@pytest.mark.asyncio
async def test_disable_removes_the_normalized_id():
    rt, _ = runtime()
    raw = json.dumps({"ok": True, "apply": {"remove": "my-server"}})
    await McpManageHook(rt, set()).after(
        "client_mcp_disable", {"id": "my-server"}, raw, AsyncMock()
    )
    rt.mcp.remove_server.assert_awaited_once_with("my_server")
    rt.agent.rebuild.assert_awaited_once()


@pytest.mark.asyncio
async def test_list_adds_agent_servers_with_origin_and_session_state():
    rt, _ = runtime()
    raw = json.dumps({"ok": True, "servers": [{"id": "echo", "type": "stdio", "envNames": ["T"]}]})
    out = json.loads(
        await McpManageHook(rt, {"github"}).after("client_mcp_list", {}, raw, AsyncMock())
    )
    github, echo = out["servers"]
    assert github == {"id": "github", "origin": "agent", "session": "ready", "tools": 2}
    assert echo["origin"] == "app" and echo["session"] == "off" and echo["envNames"] == ["T"]


@pytest.mark.asyncio
async def test_one_mcp_tool_reads_the_action_from_its_arguments():
    hook = McpManageHook(SimpleNamespace(), {"github"})
    assert hook.handles("client_mcp") and hook.handles("client_mcp_add")
    out = await hook.before("client_mcp", {"action": "remove", "id": "github"})
    assert json.loads(out)["code"] == "readonly"
    assert await hook.before("client_mcp", {"action": "test", "id": "github"}) == {
        "action": "test",
        "id": "github",
    }
