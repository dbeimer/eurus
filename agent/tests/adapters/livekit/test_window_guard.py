"""Pre-call window guard (add-window-layer D7): no RPC for a window outside the snapshot."""

import json
from types import SimpleNamespace

import pytest

from eurus.adapters.livekit.client_tools import WindowGuard, parse_manifest, wrap_tools
from eurus.agent.windows import WindowState


def win(id_, type_, actions=("close", "focus", "maximize")):
    return {
        "id": id_,
        "type": type_,
        "title": id_,
        "actions": list(actions),
        "pinned": False,
        "maximized": False,
    }


def snapshot(rev, windows, active=None):
    return {"v": 1, "epoch": "e", "rev": rev, "active": active, "windows": windows}


def entry(namespace, name, rpc, **extra):
    return {
        "namespace": namespace,
        "name": name,
        "description": "d",
        "rpc_method": rpc,
        "input_schema": {"type": "object"},
    } | extra


MANIFEST = {
    "window_types": [
        {"type": "content", "label": "contenido", "context": "content"},
        {"type": "pdf", "label": "PDF", "context": "pdf"},
        {"type": "acp", "label": "panel"},
    ],
    "contexts": [{"name": "content", "description": "x", "state": "windows.content"}],
    "tools": [
        entry("window", "list", "listWindows"),
        entry("window", "close", "closeWindow"),
        entry("window", "maximize", "maximizeWindow"),
        entry("window", "show", "showWindow"),
        entry("window", "", "windowDo"),
        entry("content", "update", "updateContent", context=["content", "pdf"], target="window"),
    ],
}


class Room:
    """Records every RPC; replies with `reply`."""

    def __init__(self, reply='{"ok": true}'):
        self.calls, self.reply = [], reply

        async def perform_rpc(**kw):
            self.calls.append((kw["method"], json.loads(kw["payload"])))
            return self.reply

        self.local_participant = SimpleNamespace(perform_rpc=perform_rpc)


async def tools_for(windows_list, active=None, reply='{"ok": true}'):
    parsed = parse_manifest(MANIFEST, ("pdf",))
    state = WindowState()
    state.declare("d", parsed.window_types)
    state.apply("d", snapshot(1, windows_list, active))
    listed = []

    async def on_list(raw):
        listed.append(raw)
        state.apply("d", raw)

    room = Room(reply)
    tools = wrap_tools(room, "d", parsed.tools, WindowGuard(parsed.targets, state, on_list))
    return {t.info.name: t for t in tools}, room, state, listed


@pytest.mark.asyncio
async def test_unknown_window_and_disallowed_action_never_reach_the_client():
    tools, room, _, _ = await tools_for([win("p", "pdf", actions=("close",))], "p")
    reply = json.loads(await tools["client_window_close"]({"windowId": "gone"}))
    assert reply == {"ok": False, "code": "unknown_window"}
    reply = json.loads(await tools["client_window_maximize"]({"windowId": "p", "on": True}))
    assert reply == {"ok": False, "code": "action_not_allowed"}
    assert room.calls == []


@pytest.mark.asyncio
async def test_without_window_id_the_active_window_is_sent():
    tools, room, _, _ = await tools_for([win("p", "pdf"), win("a", "acp")], "p")
    await tools["client_window_close"]({})
    assert room.calls == [("closeWindow", {"windowId": "p"})]


@pytest.mark.asyncio
async def test_ambiguous_content_update_asks_for_a_window():
    tools, room, _, _ = await tools_for([win("p", "pdf"), win("q", "pdf"), win("a", "acp")], "a")
    reply = json.loads(await tools["client_content_update"]({"page": 3}))
    assert reply == {"ok": False, "code": "window_required"} and room.calls == []


@pytest.mark.asyncio
async def test_full_list_refreshes_the_state_and_a_filtered_one_does_not():
    fresh = json.dumps(snapshot(2, [win("c", "content")], "c") | {"ok": True})
    tools, _, state, listed = await tools_for([win("p", "pdf")], "p", reply=fresh)
    await tools["client_window_list"]({"type": "pdf"})
    assert listed == [] and [w.id for w in state.windows("d")] == ["p"]
    await tools["client_window_list"]({})
    assert [w.id for w in state.windows("d")] == ["c"]


@pytest.mark.asyncio
async def test_state_gone_from_the_client_reaches_the_model_as_is():
    gone = '{"ok": false, "code": "state_gone"}'
    tools, room, _, _ = await tools_for([win("p", "pdf")], "p", reply=gone)
    assert await tools["client_window_close"]({"windowId": "p"}) == gone
    assert room.calls == [("closeWindow", {"windowId": "p"})]


@pytest.mark.asyncio
async def test_show_opens_by_type_without_an_open_window():
    tools, room, _, _ = await tools_for([])
    await tools["client_window_show"]({"windowId": "settings"})
    assert room.calls == [("showWindow", {"windowId": "settings"})]


@pytest.mark.asyncio
async def test_one_window_tool_guards_by_its_action_argument():
    tools, room, _, _ = await tools_for([win("p", "pdf", actions=("close", "pin"))], "p")
    act = tools["client_window"]
    assert (
        json.loads(await act({"action": "close", "windowId": "gone"}))["code"] == "unknown_window"
    )
    assert json.loads(await act({"action": "restore"}))["code"] == "action_not_allowed"
    await act({"action": "unpin"})  # needs the window's `pin`; the active window is sent
    await act({"action": "show", "windowId": "settings"})  # an app window: no snapshot target
    assert room.calls == [
        ("windowDo", {"action": "unpin", "windowId": "p"}),
        ("windowDo", {"action": "show", "windowId": "settings"}),
    ]
