import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from eurus.adapters.livekit import notice_rpc
from eurus.adapters.livekit.acp_rpc import AcpVoice, Notice
from eurus.application import proactive
from tests.adapters.livekit.test_acp_rpc import make_room, make_runtime, rpc


def handler(runtime):
    participant = SimpleNamespace(register_rpc_method=Mock())
    notice_rpc.register(participant, runtime)
    name, fn = participant.register_rpc_method.call_args.args
    assert name == "noticeOpened"
    return fn


@pytest.mark.asyncio
async def test_notice_opened_adds_context_and_does_not_speak():
    runtime, _ = make_runtime()
    reply = await handler(runtime)(rpc({"source": "acp", "kind": "task", "key": "k", "ref": "s1"}))
    assert json.loads(reply) == {"ok": True}
    [item] = runtime.agent.update_chat_ctx.call_args.args[0].items
    assert "acp" in item.text_content and "s1" in item.text_content
    runtime.session.say.assert_not_called()
    runtime.session.generate_reply.assert_not_called()


@pytest.mark.asyncio
async def test_notice_opened_without_source_errors_and_leaves_context():
    runtime, _ = make_runtime()
    reply = await handler(runtime)(rpc({"kind": "task", "key": "k"}))
    assert json.loads(reply)["ok"] is False
    runtime.agent.update_chat_ctx.assert_not_called()


@pytest.mark.asyncio
async def test_proactive_notice_once_per_batch_with_ref_and_failure_is_harmless(monkeypatch):
    monkeypatch.setattr(proactive, "GRACE", 0)
    runtime, _ = make_runtime()
    room = make_room()
    queue = AcpVoice(room, runtime).queue
    for n in ("a", "b"):
        await queue.post(Notice("s1", n, f"texto {n}"))
    await queue.task
    [call] = [
        c
        for c in room.local_participant.perform_rpc.call_args_list
        if c.kwargs["method"] == "proactiveNotice"
    ]
    payload = json.loads(call.kwargs["payload"])
    assert (payload["source"], payload["ref"]) == ("acp", "s1")
    assert payload["text"] == "texto a\ntexto b"
    assert queue.entries == []

    room.local_participant.perform_rpc.side_effect = RuntimeError("no client")
    await queue.post(Notice("s1", "c", "otro"))
    await queue.task
    assert queue.entries == []  # delivery finished despite the failed RPC
