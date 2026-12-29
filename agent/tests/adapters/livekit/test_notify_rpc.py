import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from eurus.adapters.livekit import notify_rpc
from eurus.adapters.livekit.acp_rpc import register as register_acp
from eurus.application import proactive
from tests.adapters.livekit.test_acp_rpc import NOTICE, make_room, make_runtime, rpc


def notify_handler(runtime):
    participant = SimpleNamespace(register_rpc_method=Mock())
    notify_rpc.register(participant, runtime)
    name, handler = participant.register_rpc_method.call_args.args
    assert name == "notify"
    return handler


@pytest.fixture(autouse=True)
def no_grace(monkeypatch):
    monkeypatch.setattr(proactive, "GRACE", 0)


@pytest.mark.asyncio
async def test_notify_queues_a_report_spoken_at_the_next_safe_moment():
    runtime, _ = make_runtime(agent_state="speaking")
    notify = notify_handler(runtime)
    reply = await notify(rpc({"source": "specs", "kind": "task_done", "text": "x", "key": "k"}))
    assert json.loads(reply) == {"ok": True}
    again = await notify(rpc({"source": "specs", "kind": "task_done", "text": "x", "key": "k"}))
    assert json.loads(again)["duplicate"] is True
    [entry] = runtime.proactive.entries
    assert (entry.source, entry.kind, entry.priority) == ("specs", "task_done", "report")
    runtime.session.agent_state = "listening"
    runtime.proactive.on_listening()
    await asyncio.sleep(0)
    await runtime.proactive.task
    assert (
        "sobre «task_done» (specs): x"
        in runtime.session.generate_reply.call_args.kwargs["instructions"]
    )
    assert runtime.proactive.entries == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {"source": "specs", "kind": "k", "text": "x", "priority": "question"},
        {"source": "specs", "kind": "k"},
        {"kind": "k", "text": "x"},
        {"source": "acp", "kind": "k", "text": "x"},  # reserved by its internal producer
    ],
)
async def test_notify_rejects_and_queues_nothing(payload):
    runtime, _ = make_runtime(agent_state="speaking")
    register_acp(SimpleNamespace(register_rpc_method=Mock()), make_room(), runtime)
    notify = notify_handler(runtime)
    assert json.loads(await notify(rpc(payload)))["ok"] is False
    assert runtime.proactive.entries == []


@pytest.mark.asyncio
async def test_leaving_code_keeps_other_sources():
    runtime, _ = make_runtime(agent_state="speaking")
    voice = register_acp(SimpleNamespace(register_rpc_method=Mock()), make_room(), runtime)
    voice._rpc = AsyncMock(return_value={})
    notify = notify_handler(runtime)
    await voice.acp_response(rpc(NOTICE))
    await notify(rpc({"source": "specs", "kind": "task_done", "text": "lista"}))
    runtime.agent.registry.release({"code"}, "client_left")
    await runtime.agent.registry.apply_pending()
    assert [e.source for e in runtime.proactive.entries] == ["specs"]


@pytest.mark.asyncio
async def test_a_finished_task_already_announced_is_not_announced_again():
    runtime, _ = make_runtime(agent_state="speaking")
    voice = register_acp(SimpleNamespace(register_rpc_method=Mock()), make_room(), runtime)
    voice._rpc = AsyncMock(return_value={})
    await voice.acp_response(rpc(NOTICE))
    [notice] = runtime.proactive.entries
    runtime.proactive.entries.remove(notice)
    await voice.on_stage(notice, "spoken")
    again = await voice.acp_response(rpc(NOTICE))
    assert json.loads(again)["duplicate"] is True and runtime.proactive.entries == []


@pytest.mark.asyncio
async def test_specs_of_the_bridged_project_are_silenced_others_are_not():
    runtime, _ = make_runtime(agent_state="speaking")
    runtime.state.bridge, runtime.state.bridge_cwd = "s1", "/p/app"
    notify = notify_handler(runtime)
    base = {"source": "specs", "kind": "change_complete", "text": "x"}
    reply = await notify(rpc({**base, "project": "/p/app"}))
    assert json.loads(reply)["silenced"] is True
    assert json.loads(await notify(rpc({**base, "project": "/p/other"}))) == {"ok": True}
    runtime.state.bridge, runtime.state.bridge_cwd = None, ""
    assert json.loads(await notify(rpc({**base, "project": "/p/app"}))) == {"ok": True}
    assert len(runtime.proactive.entries) == 2


@pytest.mark.asyncio
async def test_notify_keeps_the_notice_in_the_model_history():
    from livekit.agents.llm import ChatContext

    runtime, _ = make_runtime(agent_state="speaking")
    runtime.agent.chat_ctx = ChatContext()
    runtime.agent.update_chat_ctx = AsyncMock()
    notify = notify_handler(runtime)
    payload = {"source": "shortcuts", "kind": "shortcut_done", "text": "«X» terminó: 42"}
    await notify(rpc({**payload, "key": "ab12"}))
    [ctx] = runtime.agent.update_chat_ctx.call_args.args
    assert "shortcuts · shortcut_done · key=ab12: «X» terminó: 42" in ctx.items[-1].text_content


@pytest.mark.asyncio
async def test_mailbox_fields_are_optional_and_without_them_nothing_changes():
    runtime, _ = make_runtime(agent_state="speaking")
    notify = notify_handler(runtime)
    await notify(rpc({"source": "specs", "kind": "task_done", "text": "x", "key": "k"}))
    [entry] = runtime.proactive.entries
    assert (entry.subject, entry.origin, entry.data) == ("specs", ("specs", "k"), None)
    assert entry.hold == 0 and entry.expires is None


@pytest.mark.asyncio
async def test_subject_origin_hold_and_expires_are_taken_from_the_payload():
    runtime, _ = make_runtime(agent_state="speaking")
    notify = notify_handler(runtime)
    payload = {"source": "ci", "kind": "build", "text": "x", "subject": "repo", "origin": "b1"}
    await notify(rpc({**payload, "hold": 2, "expires": 30}))
    [entry] = runtime.proactive.entries
    assert (entry.subject, entry.origin, entry.hold, entry.expires) == (
        "repo",
        ("ci", "b1"),
        2.0,
        30.0,
    )
    bad = json.loads(await notify(rpc({**payload, "key": "z", "hold": -1})))
    assert bad["ok"] is False and "hold" in bad["error"]


@pytest.mark.asyncio
async def test_supersedes_replaces_the_waiting_notice_of_its_origin_and_without_it_accumulates():
    runtime, _ = make_runtime(agent_state="speaking")
    notify = notify_handler(runtime)
    base = {"source": "ci", "kind": "build", "origin": "build"}
    await notify(rpc({**base, "text": "compilando"}))
    await notify(rpc({**base, "text": "falló", "supersedes": True}))
    [entry] = runtime.proactive.entries
    assert entry.text == "falló"  # only the second is said
    await notify(rpc({**base, "text": "otra vez"}))  # no `supersedes`: both contents, in order
    [entry] = runtime.proactive.entries
    assert entry.text == "falló\notra vez" and entry.merges == 2


@pytest.mark.asyncio
async def test_a_told_notice_leaves_its_line_whoever_sent_it():
    from livekit.agents.llm import ChatContext

    from eurus.agent.tool_search import NOTICE
    from eurus.application.proactive import Entry

    runtime, _ = make_runtime()
    runtime.agent.chat_ctx = ChatContext()

    async def update(ctx):
        runtime.agent.chat_ctx = ctx

    runtime.agent.update_chat_ctx.side_effect = update
    notify = notify_handler(runtime)
    await notify(rpc({"source": "specs", "kind": "task_done", "text": "x" * 400, "key": "k"}))
    await runtime.proactive.task
    [kept] = runtime.agent.chat_ctx.items  # already in the history: only marked, never twice
    assert kept.extra[NOTICE]["told"] is True
    await runtime.proactive.post(Entry("ci", "build", "b1", "falló " * 80))  # nobody kept this one
    await runtime.proactive.task
    line = runtime.agent.chat_ctx.items[-1].text_content
    assert line.startswith("[notification] ") and "ci · build · ya dicho · ref h" in line
