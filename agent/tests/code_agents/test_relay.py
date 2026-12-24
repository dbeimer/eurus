import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from eurus.adapters.livekit.acp_relay import PAGE, TEXT_CAP, AcpRelay, messages


class Core:
    def __init__(self):
        self.listeners, self.calls = [], []

    def keep_alive(self):
        pass

    async def call(self, op, timeout=30, **args):
        self.calls.append((op, args))
        if op == "attach":
            return {
                "session": args["id"],
                "init": {"cwd": "/p"},
                "busy": True,
                "title": "T",
                "replay": [{"sessionUpdate": "user_message_chunk"}],
                "requests": [{"id": "perm-1", "kind": "permission"}],
            }
        if op == "list":
            return {"sessions": [{"session": "a"}]}
        return {"ok": True}


class Writer:
    def __init__(self):
        self.lines = []

    async def write(self, text):
        self.lines.append(json.loads(text))

    async def aclose(self):
        pass


def room():
    writer = Writer()
    participant = SimpleNamespace(
        register_rpc_method=Mock(),
        stream_text=AsyncMock(return_value=writer),
        perform_rpc=AsyncMock(return_value="{}"),
    )
    return SimpleNamespace(local_participant=participant, on=Mock()), writer


def handlers(participant):
    return {c.args[0]: c.args[1] for c in participant.register_rpc_method.call_args_list}


def rpc(payload, caller="phone"):
    return SimpleNamespace(payload=json.dumps(payload), caller_identity=caller)


@pytest.mark.asyncio
async def test_open_streams_replay_requests_then_live_in_order():
    r, writer = room()
    core = Core()
    relay = AcpRelay(r, core)
    relay.register()
    h = handlers(r.local_participant)
    # A live event that races the attach reply waits behind the replay.
    relay.viewers.clear()
    reply = json.loads(await h["acpOpen"](rpc({"id": "a"})))
    assert reply == {"session": "a", "init": {"cwd": "/p"}, "busy": True, "title": "T", "older": 0}
    for listener in core.listeners:
        listener({"ev": "update", "id": "a", "sub": "phone", "update": {"sessionUpdate": "x"}})
        listener({"ev": "update", "id": "a", "sub": "other", "update": {}})
    await asyncio.sleep(0.05)
    assert [line["ev"] for line in writer.lines] == ["update", "request", "live", "update"]
    assert writer.lines[0]["replay"] is True and writer.lines[-1]["update"] == {
        "sessionUpdate": "x"
    }
    r.local_participant.stream_text.assert_awaited_with(
        destination_identities=["phone"], topic="acp/a"
    )


@pytest.mark.asyncio
async def test_prompt_respond_and_events_only_to_clients_that_used_it():
    r, _ = room()
    core = Core()
    relay = AcpRelay(r, core)
    relay.register()
    h = handlers(r.local_participant)
    await h["acpPrompt"](rpc({"id": "a", "text": "hola"}))
    await h["acpRespond"](rpc({"request": "perm-1", "option": "ok"}))
    assert ("prompt", {"id": "a", "content": "hola", "sub": "phone"}) in core.calls
    assert ("respond", {"request": "perm-1", "option": "ok"}) in core.calls
    big = {"id": "e1", "kind": "write", "newText": "x" * (TEXT_CAP + 10)}
    for listener in core.listeners:
        listener({"ev": "request", "request": big})
    await asyncio.sleep(0.05)
    call = r.local_participant.perform_rpc.await_args.kwargs
    assert call["destination_identity"] == "phone" and call["method"] == "acpRequest"
    sent = json.loads(call["payload"])["request"]
    assert sent["truncated"] and len(sent["newText"]) < TEXT_CAP + 5


@pytest.mark.asyncio
async def test_leaving_detaches():
    r, _ = room()
    core = Core()
    relay = AcpRelay(r, core)
    relay.register()
    await handlers(r.local_participant)["acpOpen"](rpc({"id": "a"}))
    relay.forget("phone")
    await asyncio.sleep(0.05)
    assert ("detach", {"id": "a", "sub": "phone"}) in core.calls and not relay.viewers


def test_messages_group_like_the_phone():
    chunk = lambda k: {"sessionUpdate": k}  # noqa: E731
    replay = [
        chunk("plan"),
        chunk("user_message_chunk"),
        chunk("agent_message_chunk"),
        chunk("plan"),
        chunk("agent_message_chunk"),
        chunk("tool_call"),
        chunk("tool_call_update"),
        chunk("tool_call"),
        chunk("agent_message_chunk"),
    ]
    sizes = [len(m) for m in messages(replay)]
    assert sizes == [1, 1, 3, 2, 1, 1]


@pytest.mark.asyncio
async def test_open_sends_last_page_and_older_pages_on_demand():
    r, writer = room()
    core = Core()
    history = [{"sessionUpdate": "tool_call", "n": i} for i in range(PAGE + 5)]
    attach = core.call

    async def call(op, timeout=30, **args):
        out = await attach(op, timeout, **args)
        return {**out, "replay": history} if op == "attach" else out

    core.call = call
    relay = AcpRelay(r, core)
    relay.register()
    h = handlers(r.local_participant)
    assert json.loads(await h["acpOpen"](rpc({"id": "a"})))["older"] == 5
    assert json.loads(await h["acpOlder"](rpc({"id": "a", "before": 5}))) == {"start": 0}
    await asyncio.sleep(0.05)
    sent = [line["update"]["n"] for line in writer.lines if line["ev"] == "update"]
    assert sent == list(range(5, PAGE + 5))
    older = writer.lines[-1]
    assert older["ev"] == "older" and [u["n"] for u in older["updates"]] == list(range(5))


@pytest.mark.asyncio
async def test_a_change_during_the_announce_is_announced_too():
    r, _ = room()
    core = Core()
    relay = AcpRelay(r, core)
    relay.clients.add("phone")
    sent = asyncio.Event()

    async def slow(**kwargs):
        sent.set()
        await asyncio.sleep(0.05)
        return "{}"

    r.local_participant.perform_rpc = AsyncMock(side_effect=slow)
    core.listeners[0]({"ev": "sessions"})  # a turn starts
    await sent.wait()
    core.listeners[0]({"ev": "sessions"})  # it ends while the first call is out
    await asyncio.sleep(0.8)
    assert r.local_participant.perform_rpc.await_count == 2


@pytest.mark.asyncio
async def test_questions_are_not_relayed_to_the_iphone():
    r, _ = room()
    core = Core()
    plain = core.call

    async def call(op, timeout=30, **args):
        out = await plain(op, timeout, **args)
        listed = [{"id": "q-1", "kind": "question"}, {"id": "p-1", "kind": "permission"}]
        return {**out, "requests": listed} if op == "requests" else out

    core.call = call
    relay = AcpRelay(r, core)
    relay.register()
    out = json.loads(await handlers(r.local_participant)["acpRequests"](rpc({})))
    assert [q["id"] for q in out["requests"]] == ["p-1"]
    told = []
    relay._tell = lambda method, payload: told.append(method)
    relay._on_event({"ev": "request", "request": {"id": "q-2", "kind": "question"}})
    assert told == []
