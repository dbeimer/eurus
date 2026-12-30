import asyncio
import json
import os
from collections import deque
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from livekit.agents import function_tool, llm

from eurus.adapters.livekit import acp_outbox, acp_rpc
from eurus.adapters.livekit.acp_rpc import AcpVoice
from eurus.application import proactive


class FakeHandle:
    """What generate_reply/say return: playout finishes when the test releases it."""

    def __init__(self, interrupted=False):
        self.interrupted = interrupted
        self.released = asyncio.Event()

    async def wait_for_playout(self):
        await self.released.wait()

    def done(self):
        return self.released.is_set()


def make_runtime(agent_state="listening", handle=None):
    state = SimpleNamespace(
        conversation_id=0, session_id="s", activity=deque(), bridge=None, bridge_label=""
    )
    state.messages = []
    state.message = lambda role, text: state.messages.append((role, text))
    bus = Mock(emit=AsyncMock())
    callbacks = {}
    handle = handle or FakeHandle()
    handle.released.set()
    session = SimpleNamespace(
        generate_reply=Mock(return_value=handle),
        say=Mock(return_value=handle),
        on=lambda name: lambda cb: callbacks.__setitem__(name, cb),
        agent_state=agent_state,
        current_speech=None,
        user_state="listening",
    )
    from eurus.agent.contexts import ContextRegistry, default_contexts

    registry = ContextRegistry()
    for context in default_contexts():
        registry.register(context)
    agent = SimpleNamespace(
        tools=[],
        registry=registry,
        rebuild=AsyncMock(),
        chat_ctx=llm.ChatContext(),
        update_chat_ctx=AsyncMock(),
    )
    runtime = SimpleNamespace(
        state=state, bus=bus, session=session, agent=agent, stopped=asyncio.Event()
    )
    return runtime, callbacks


def make_room():
    client = SimpleNamespace(identity="voice_user")
    return SimpleNamespace(
        local_participant=SimpleNamespace(
            perform_rpc=AsyncMock(return_value="{}"), set_attributes=AsyncMock()
        ),
        remote_participants={"voice_user": client},
    )


def rpc(payload):
    return SimpleNamespace(payload=json.dumps(payload))


PERMISSION = {
    "requestId": "r1",
    "question": "Run npm test",
    "options": [
        {"id": "allow", "label": "Permitir", "intent": "allow"},
        {"id": "deny", "label": "Rechazar", "intent": "deny"},
    ],
    "toolCall": {"title": "Run npm test", "kind": "execute", "rawInput": {"cmd": "npm test"}},
}


def registered(voice):
    participant = SimpleNamespace(register_rpc_method=Mock())
    voice.register(participant)
    return {c.args[0]: c.args[1] for c in participant.register_rpc_method.call_args_list}


def stages(runtime, kind="CODE_AGENT_TURN_DONE"):
    return [c.args[1]["stage"] for c in runtime.bus.emit.call_args_list if c.args[0] == kind]


async def settle(voice):
    """Let the drain task run to completion (grace is patched to 0 in these tests)."""
    for _ in range(6):
        await asyncio.sleep(0)
    if voice._drain_task is not None and not voice._drain_task.done():
        await voice._drain_task


@pytest.fixture(autouse=True)
def fast_grace(monkeypatch):
    monkeypatch.setattr(proactive, "GRACE", 0)


@pytest.fixture(autouse=True)
def ops_over_room_rpc(monkeypatch):
    """These tests script the code-agent operations as the desktop answered them over room RPC
    (`listAcpSessions`, `sendToAcp`…); the mapping to the core is tested in tests/code_agents."""

    async def old_transport(self, method, payload):
        return await self._client_rpc(method, payload)

    monkeypatch.setattr(AcpVoice, "_acp", old_transport)


def told(runtime):
    """What the notice turn gives the model: the updates stored in the history + instructions."""
    stored = runtime.agent.update_chat_ctx.call_args
    texts = [i.text_content for i in stored.args[0].items] if stored else []
    updates = [t for t in texts if t and acp_rpc.UPDATE_TAG in t]
    return "\n".join([*updates, runtime.session.generate_reply.call_args.kwargs["instructions"]])


NOTICE = {"session": "acp-1", "turnId": "turn-1", "response": "Done. " * 400}
NO_AUTO_REPLY = {"auto_reply": False, "auto_reply_limit": 2}


@pytest.mark.asyncio
async def test_acp_response_is_stored_then_spoken_once_at_a_safe_moment():
    runtime, _ = make_runtime(agent_state="speaking")
    voice = AcpVoice(make_room(), runtime, code_agents=NO_AUTO_REPLY)
    reply = json.loads(await voice.acp_response(rpc(NOTICE)))
    assert reply == {"ok": True}
    await settle(voice)
    runtime.session.generate_reply.assert_not_called()
    emitted = runtime.bus.emit.call_args.args
    assert emitted[0] == "CODE_AGENT_TURN_DONE" and "[ref r" in emitted[1]["response"]
    assert len(emitted[1]["response"]) < acp_rpc.RESPONSE_CAP
    assert emitted[1]["stage"] == "received" and emitted[1]["turnId"] == "turn-1"
    runtime.session.agent_state = "listening"
    voice._on_state(SimpleNamespace(new_state="listening"))
    await settle(voice)
    runtime.session.generate_reply.assert_called_once()
    kwargs = runtime.session.generate_reply.call_args.kwargs
    assert kwargs["tool_choice"] == "none"
    # the update lives in the history once; the instructions only point at it
    assert "Done." not in kwargs["instructions"] and "Done." in told(runtime)
    assert stages(runtime) == ["received", "spoken"] and voice.notices == {}
    # the update itself is persisted so later turns have a source for the announcement
    persisted = runtime.agent.update_chat_ctx.call_args.args[0].items[-1]
    assert persisted.role == "user" and acp_rpc.UPDATE_TAG in persisted.text_content
    assert persisted.text_content.startswith(acp_rpc.UPDATE_TAG)  # one line, the reply


@pytest.mark.asyncio
async def test_duplicate_turn_is_acknowledged_and_ignored():
    runtime, _ = make_runtime(agent_state="speaking")
    voice = AcpVoice(make_room(), runtime)
    await voice.acp_response(rpc(NOTICE))
    again = json.loads(await voice.acp_response(rpc(NOTICE)))
    assert again == {"ok": True, "duplicate": True}
    assert len(voice.notices) == 1 and stages(runtime) == ["received"]


@pytest.mark.asyncio
async def test_one_notice_with_the_open_tasks_and_none_for_what_was_seen_on_screen():
    runtime, _ = make_runtime(agent_state="speaking")
    voice = AcpVoice(make_room(), runtime)
    voice.questions.tasks = SimpleNamespace(cover=AsyncMock(return_value="Tareas: demo/x"))
    await voice.acp_response(rpc({**NOTICE, "turnId": "turn-seen-1-a"}))
    assert not voice.notices and stages(runtime) == ["received"]
    await voice.acp_response(rpc(NOTICE))
    (notice,) = voice.notices.values()
    assert voice.body(notice).endswith("Tareas: demo/x") and "Tareas" not in notice.text


@pytest.mark.asyncio
async def test_notices_are_grouped_into_one_reply():
    runtime, _ = make_runtime(agent_state="speaking")
    voice = AcpVoice(make_room(), runtime)
    for i in range(3):
        await voice.acp_response(rpc({"session": f"s{i}", "turnId": f"t{i}", "response": f"r{i}"}))
    runtime.session.agent_state = "listening"
    voice._on_state(SimpleNamespace(new_state="listening"))
    await settle(voice)
    runtime.session.generate_reply.assert_called_once()
    instructions = told(runtime)
    assert all(f"{acp_rpc.UPDATE_TAG} r{i}" in instructions for i in range(3))
    assert stages(runtime) == ["received"] * 3 + ["spoken"] * 3


@pytest.mark.asyncio
async def test_old_notice_is_announced_generically(monkeypatch):
    runtime, _ = make_runtime(agent_state="speaking")
    voice = AcpVoice(make_room(), runtime)
    await voice.acp_response(rpc({"session": "s", "turnId": "t", "response": "secret detail"}))
    voice.notices[("s", "t")].received_at -= proactive.TTL + 1
    runtime.session.agent_state = "listening"
    voice._on_state(SimpleNamespace(new_state="listening"))
    await settle(voice)
    instructions = told(runtime)
    assert acp_rpc.STALE_TEXT in instructions and "secret detail" not in instructions
    assert stages(runtime) == ["received", "stale", "spoken"]


@pytest.mark.asyncio
async def test_pending_permission_blocks_until_resolved():
    runtime, _ = make_runtime()
    voice = AcpVoice(make_room(), runtime, code_agents=NO_AUTO_REPLY)
    task = asyncio.create_task(voice.request_permission(rpc(PERMISSION)))
    await settle(voice)
    runtime.session.generate_reply.reset_mock()
    await voice.acp_response(rpc(NOTICE))
    await settle(voice)
    runtime.session.generate_reply.assert_not_called()
    voice._user_turn()  # the user answered
    await voice._choose("allow")
    await task
    await settle(voice)
    runtime.session.generate_reply.assert_called_once()
    assert runtime.session.generate_reply.call_args.kwargs["tool_choice"] == "none"


@pytest.mark.asyncio
async def test_current_speech_blocks_until_listening_again():
    runtime, _ = make_runtime()
    runtime.session.current_speech = SimpleNamespace(done=lambda: False)  # tool-running turn
    voice = AcpVoice(make_room(), runtime)
    await voice.acp_response(rpc(NOTICE))
    await settle(voice)
    runtime.session.generate_reply.assert_not_called()
    runtime.session.current_speech = None
    voice._on_state(SimpleNamespace(new_state="listening"))
    await settle(voice)
    runtime.session.generate_reply.assert_called_once()


@pytest.mark.asyncio
async def test_user_speaking_during_grace_postpones_the_notice(monkeypatch):
    monkeypatch.setattr(proactive, "GRACE", 5)
    runtime, callbacks = make_runtime()
    voice = AcpVoice(make_room(), runtime)
    voice.register(SimpleNamespace(register_rpc_method=Mock()))
    await voice.acp_response(rpc(NOTICE))
    await asyncio.sleep(0)
    callbacks["user_state_changed"](SimpleNamespace(new_state="speaking"))
    await asyncio.wait_for(voice._drain_task, 1)
    runtime.session.generate_reply.assert_not_called()
    assert voice.notices[("acp-1", "turn-1")].stage == "received"
    monkeypatch.setattr(proactive, "GRACE", 0)
    callbacks["agent_state_changed"](SimpleNamespace(new_state="listening"))
    await settle(voice)
    runtime.session.generate_reply.assert_called_once()


@pytest.mark.asyncio
async def test_forced_stop_without_message_returns_notice_then_gives_up():
    # interrupt(force=True) with no user turn: the notice goes back to the mailbox.
    handle = FakeHandle(interrupted=True)
    runtime, _ = make_runtime(handle=handle)
    voice = AcpVoice(make_room(), runtime)
    await voice.acp_response(rpc(NOTICE))
    await settle(voice)
    notice = voice.notices[("acp-1", "turn-1")]
    assert notice.stage == "received" and notice.attempts == 1
    for _ in range(proactive.RETRIES):
        voice._on_state(SimpleNamespace(new_state="listening"))
        await settle(voice)
    assert voice.notices == {} and stages(runtime)[-1] == "dropped"
    assert runtime.session.generate_reply.call_count == proactive.RETRIES + 1


@pytest.mark.asyncio
async def test_clear_drops_pending_notices_silently():
    runtime, _ = make_runtime(agent_state="speaking")
    voice = AcpVoice(make_room(), runtime)
    await voice.acp_response(rpc(NOTICE))
    await voice.clear()
    assert voice.notices == {} and stages(runtime) == ["received", "dropped"]
    runtime.session.agent_state = "listening"
    voice._on_state(SimpleNamespace(new_state="listening"))
    await settle(voice)
    runtime.session.generate_reply.assert_not_called()


@pytest.mark.asyncio
async def test_mailbox_keeps_the_newest_eight():
    runtime, _ = make_runtime(agent_state="speaking")
    voice = AcpVoice(make_room(), runtime)
    for i in range(proactive.LIMIT + 1):
        await voice.acp_response(rpc({"session": "s", "turnId": f"t{i}", "response": "x"}))
    assert len(voice.notices) == proactive.LIMIT and ("s", "t0") not in voice.notices
    dropped = [
        c.args[1]
        for c in runtime.bus.emit.call_args_list
        if c.args[0] == "CODE_AGENT_TURN_DONE" and c.args[1]["stage"] == "dropped"
    ]
    assert [d["turnId"] for d in dropped] == ["t0"]


@pytest.mark.asyncio
async def test_uncorrelated_and_empty_responses_are_accepted():
    runtime, _ = make_runtime()
    voice = AcpVoice(make_room(), runtime)
    assert json.loads(await voice.acp_response(rpc({"response": "legacy client"}))) == {"ok": True}
    dup = json.loads(await voice.acp_response(rpc({"response": "legacy client"})))
    assert dup["duplicate"] is True
    await voice.acp_response(rpc({"session": "s", "turnId": "t", "response": ""}))
    await settle(voice)
    instructions = told(runtime)
    assert "legacy client" in instructions and "(empty)" in instructions


@pytest.mark.asyncio
async def test_summary_failure_degrades_to_fixed_phrase():
    runtime, _ = make_runtime()
    runtime.session.generate_reply = Mock(side_effect=RuntimeError("llm down"))
    voice = AcpVoice(make_room(), runtime)
    await voice.acp_response(rpc(NOTICE))
    await settle(voice)
    runtime.session.say.assert_called_once_with(acp_rpc.FALLBACK_NOTICE)
    assert stages(runtime) == ["received", "spoken"]


@pytest.mark.asyncio
async def test_sentinel_reaches_activity_but_never_the_log(tmp_path):
    from loguru import logger

    from eurus.adapters.observability.logging import record_event
    from eurus.application.events import EventBus
    from eurus.application.state import ConversationState

    state = ConversationState()
    bus = EventBus(state.session_id)
    bus.subscribe(state.on_event)
    lines = []
    handle = logger.add(lambda m: lines.append(str(m)), level="DEBUG")
    bus.subscribe(record_event)
    runtime, _ = make_runtime(agent_state="speaking")
    runtime.state, runtime.bus = state, bus
    voice = AcpVoice(make_room(), runtime)
    try:
        await voice.acp_response(rpc({"session": "s", "turnId": "t", "response": "SENTINEL-42"}))
        await voice.acp_response(rpc({"session": "s", "turnId": "t2", "response": "SENTINEL-42"}))
        voice.notices[("s", "t2")].received_at -= proactive.TTL + 1
        await voice.acp_response(rpc({"session": "s", "turnId": "t3", "response": "SENTINEL-42"}))
        await voice.clear()
        runtime.session.agent_state = "listening"
        await voice.acp_response(rpc({"session": "s", "turnId": "t4", "response": "SENTINEL-42"}))
        await settle(voice)
        await asyncio.sleep(0.05)
    finally:
        logger.remove(handle)
        await bus.aclose()
    logged = [line for line in lines if "CODE_AGENT_TURN_DONE" in line]
    assert len(logged) >= 4 and all("SENTINEL-42" not in line for line in logged)
    assert any(e.payload.get("response") == "SENTINEL-42" for e in state.activity)


@pytest.mark.asyncio
async def test_acp_tool_call_is_recorded_without_speaking():
    runtime, _ = make_runtime()
    voice = AcpVoice(make_room(), runtime)
    await voice.acp_tool_call(rpc({"title": "Edit file", "status": "in_progress"}))
    runtime.session.generate_reply.assert_not_called()
    assert runtime.bus.emit.call_args.args[0] == "CODE_AGENT_TOOL"
    assert runtime.bus.emit.call_args.args[1]["title"] == "Edit file"


@pytest.mark.asyncio
async def test_subagent_lifecycle_waits_in_the_mailbox_and_joins_the_report():
    runtime, _ = make_runtime(agent_state="speaking")
    voice = AcpVoice(make_room(), runtime)
    await voice.acp_tool_call(rpc({"kind": "subagent_started", "title": "senior-architect"}))
    await voice.acp_tool_call(
        rpc({"kind": "subagent_completed", "title": "senior-architect", "report": "Plan: " * 500})
    )
    await voice.acp_response(rpc(NOTICE))
    await settle(voice)
    runtime.session.generate_reply.assert_not_called()  # never talks over the user
    runtime.session.agent_state = "listening"
    voice._on_state(SimpleNamespace(new_state="listening"))
    await settle(voice)
    runtime.session.generate_reply.assert_called_once()  # one report for what is left
    text = told(runtime)
    # the start was made obsolete by its own end before it was ever said
    assert "2 new notice(s)" in text and "Done." in text and "report:" in text
    assert "subagent 'senior-architect' started" not in text
    assert text.index("report:") < text.index("Done.")
    asked = runtime.session.generate_reply.call_args.kwargs["instructions"]
    assert len(text) - len(asked) < 2 * acp_rpc.RESPONSE_CAP + len(acp_rpc.UPDATE_TAG) + 300
    assert stages(runtime) == ["received", "spoken"] and voice.notices == {}  # only the task


@pytest.mark.asyncio
async def test_permission_answered_through_choose_tool():
    runtime, callbacks = make_runtime()
    room = make_room()
    voice = AcpVoice(room, runtime)
    registered(voice)
    task = asyncio.create_task(voice.request_permission(rpc(PERMISSION)))
    await settle(voice)
    names = {t.info.name for t in voice.tools}
    assert names == {"permission_choose", "permission_describe"}
    assert "permission" in runtime.agent.registry.active  # published by rebuild
    runtime.agent.rebuild.assert_awaited_once()
    prompt = told(runtime)
    assert "deny" in prompt and "exact labels" not in prompt
    choose = next(t for t in voice.tools if t.info.name == "permission_choose")
    describe = next(t for t in voice.tools if t.info.name == "permission_describe")
    assert json.loads(await describe())["rawInput"] == {"cmd": "npm test"}
    assert "Unknown option" in await choose(option_id="nope")
    # The client learns when the question was read and when the user keeps talking.
    callbacks["agent_state_changed"](SimpleNamespace(new_state="listening"))
    callbacks["user_input_transcribed"](SimpleNamespace(is_final=True))
    await asyncio.sleep(0)
    await choose(option_id="allow")
    assert json.loads(await task) == {"decision": "answered", "optionId": "allow"}
    await asyncio.sleep(0)
    assert runtime.agent.registry.pending == {"permission"}  # leaves at the next turn
    methods = [c.kwargs["method"] for c in room.local_participant.perform_rpc.call_args_list]
    assert methods == ["permissionQuestionReady", "permissionCountdownReset"]
    stages = [
        c.args[1].get("stage")
        for c in runtime.bus.emit.call_args_list
        if c.args[0] != "NOTICE"  # the queue's own events
    ]
    assert stages == ["asked", "answered"]


@pytest.mark.asyncio
async def test_permission_timeout_keeps_question_for_next_round(monkeypatch):
    monkeypatch.setattr(acp_rpc, "ROUND_TIMEOUT", 0.01)
    runtime, _ = make_runtime()
    voice = AcpVoice(make_room(), runtime)
    first = json.loads(await voice.request_permission(rpc(PERMISSION)))
    assert first == {"decision": "timeout"} and "r1" in voice.pending
    task = asyncio.create_task(voice.request_permission(rpc(PERMISSION)))
    await asyncio.sleep(0)
    runtime.session.generate_reply.assert_called_once()  # not read again
    await voice._choose("deny")
    assert json.loads(await task) == {"decision": "answered", "optionId": "deny"}


@pytest.mark.asyncio
async def test_permission_cancelled_by_client():
    runtime, _ = make_runtime()
    voice = AcpVoice(make_room(), runtime)
    task = asyncio.create_task(voice.request_permission(rpc(PERMISSION)))
    await asyncio.sleep(0)
    await voice.cancel_permission(rpc({"requestId": "r1"}))
    assert json.loads(await task) == {"decision": "cancelled"}
    assert voice.pending == {}


@pytest.mark.asyncio
async def test_permission_rejects_malformed_requests():
    runtime, _ = make_runtime()
    voice = AcpVoice(make_room(), runtime)
    assert json.loads(await voice.request_permission(rpc({})))["decision"] == "error"
    bad = {"requestId": "r2", "options": []}
    assert json.loads(await voice.request_permission(rpc(bad)))["decision"] == "error"
    runtime.session.generate_reply.assert_not_called()


# -- outbox and bridge ------------------------------------------------------------------------

PANELS = [{"session": "acp-1", "cwd": "/w/pagos", "isActive": True}, {"session": "acp-2"}]


def client(sessions=PANELS, busy=None):
    """perform_rpc that answers listAcpSessions and sendToAcp like the desktop client."""
    busy = busy if busy is not None else {}

    async def perform_rpc(**kw):
        method, payload = kw["method"], json.loads(kw["payload"] or "{}")
        if method == "listAcpSessions":
            return json.dumps({"sessions": sessions})
        if method == "sendToAcp":
            if busy.get("on"):
                return json.dumps({"success": False, "error": "busy"})
            return json.dumps({"success": True, "session": payload.get("session"), "turnId": "t"})
        return "{}"

    room = make_room()
    room.local_participant.perform_rpc = AsyncMock(side_effect=perform_rpc)
    return room


def sends(room):
    return [
        json.loads(c.kwargs["payload"])
        for c in room.local_participant.perform_rpc.call_args_list
        if c.kwargs["method"] == "sendToAcp"
    ]


def events(runtime, kind):
    return [c.args[1] for c in runtime.bus.emit.call_args_list if c.args[0] == kind]


def waiting(voice):
    """session → texts that wait in the outbox."""
    return {
        s: [e.text for e in voice.outbox.pending(s)]
        for s in {e.subject for e in voice.outbox.pending()}
    }


async def queue(voice, session, *texts):
    """Queue each text as the order of a different user turn."""
    for text in texts:
        voice._user_turns += 1
        await voice.outbox.add(session, text)


HEADER = acp_outbox.QUEUED_HEADER


@pytest.mark.asyncio
async def test_busy_send_queues_and_turn_end_delivers_joined_in_order():
    runtime, _ = make_runtime()
    busy = {"on": True}
    room = client(busy=busy)
    voice = AcpVoice(room, runtime)
    first = await voice.send("acp-1", "uno")
    voice._user_turns += 1
    second = await voice.send("acp-1", "dos")
    assert (first, second) == ("queued", "queued") and (first.id, second.id) == ("q1", "q2")
    assert waiting(voice) == {"acp-1": ["uno", "dos"]}
    assert stages(runtime, "CODE_AGENT_OUTBOX") == ["queued", "queued"]
    assert [e["id"] for e in events(runtime, "CODE_AGENT_OUTBOX")] == ["q1", "q2"]
    # still busy at this turn end: the outbox is kept
    await voice.acp_response(rpc({"session": "acp-1", "turnId": "t1", "response": "a"}))
    assert waiting(voice) == {"acp-1": ["uno", "dos"]}
    busy["on"] = False
    await voice.acp_response(rpc({"session": "acp-1", "turnId": "t2", "response": "b"}))
    sent = {"message": f"{HEADER}\n1. uno\n2. dos", "session": "acp-1", "waitForResponse": False}
    assert sends(room)[-1] == sent
    assert waiting(voice) == {} and stages(runtime, "CODE_AGENT_OUTBOX")[-1] == "sent"
    assert events(runtime, "CODE_AGENT_OUTBOX")[-1]["ids"] == ["q1", "q2"]
    assert await voice.send("acp-1", "tres") == "sent"


@pytest.mark.asyncio
async def test_outbox_keeps_the_newest_eight_and_clear_empties_it():
    runtime, _ = make_runtime()
    voice = AcpVoice(client(), runtime)
    await queue(voice, "acp-1", *[f"m{i}" for i in range(acp_rpc.OUTBOX_LIMIT + 1)])
    texts = waiting(voice)["acp-1"]
    assert texts[0] == "m1" and len(texts) == acp_rpc.OUTBOX_LIMIT
    dropped = [e for e in events(runtime, "CODE_AGENT_OUTBOX") if e["stage"] == "dropped"]
    assert [(e["id"], e["text"], e["reason"]) for e in dropped] == [("q1", "m0", "limit")]
    await voice.clear()
    assert waiting(voice) == {}


@pytest.mark.asyncio
async def test_two_sends_of_one_user_turn_are_one_order_with_the_first_id():
    runtime, _ = make_runtime()
    voice = AcpVoice(client(busy={"on": True}), runtime)
    first = await voice.send("acp-1", "uno")
    second = await voice.send("acp-1", "dos")
    assert first.id == second.id == "q1"
    assert waiting(voice) == {"acp-1": ["uno\ndos"]}
    assert voice.outbox.pending("acp-1")[0].origin == ("acp-1", 0)


@pytest.mark.asyncio
async def test_wrapped_send_tool_queues_on_busy_in_event_mode():
    from livekit.agents.llm import ToolContext

    runtime, _ = make_runtime()
    voice = AcpVoice(client(), runtime)
    schema = {"name": "acp_send", "description": "d", "parameters": {"type": "object"}}

    async def raw_send(raw_arguments: dict) -> str:
        return json.dumps({"success": False, "error": "busy"})

    other = function_tool(raw_send, raw_schema={**schema, "name": "acp_list_sessions"})
    tools = voice.wrap_tools([function_tool(raw_send, raw_schema=schema), other])
    send = ToolContext(tools).function_tools["acp_send"]
    assert tools[1] is not other  # `acp_list_sessions` is wrapped too (adds `queued`)
    reply = json.loads(await send(raw_arguments={"message": "x", "session": "acp-2"}))
    assert reply == {"success": True, "queued": True, "session": "acp-2", "id": "q1"}
    # session omitted: the active panel; inline mode keeps the client's answer
    reply = json.loads(await send(raw_arguments={"message": "y"}))
    assert reply["session"] == "acp-1" and reply["id"] == "q1"
    assert waiting(voice) == {"acp-2": ["x"], "acp-1": ["y"]}
    inline = json.loads(await send(raw_arguments={"message": "z", "waitForResponse": True}))
    assert inline == {"success": False, "error": "busy"}


@pytest.mark.asyncio
async def test_bridge_label_of_isolated_session_shows_repo_and_branch():
    runtime, _ = make_runtime()
    panel = {
        "session": "acp-9",
        "cwd": "/h/.eurus/worktrees/eurus-v1-ab12/acp-9",
        "repo": "/w/eurus-v1",
        "branch": "eurus/acp-9",
        "isActive": True,
    }
    assert await AcpVoice(client(sessions=[panel]), runtime).bridge_enter(None) == "bridge_on"
    assert runtime.state.bridge_label == "eurus-v1 · eurus/acp-9"


@pytest.mark.asyncio
async def test_bridge_enter_and_exit_change_state_and_emit():
    runtime, _ = make_runtime()
    voice = AcpVoice(client(), runtime)
    assert await voice.bridge_enter(None) == "bridge_on"
    assert (runtime.state.bridge, runtime.state.bridge_label) == ("acp-1", "pagos")
    runtime.session.say.assert_called_once_with(voice.cfg["phrases"]["enter"])
    assert events(runtime, "BRIDGE_CHANGED") == [{"active": True, "session": "acp-1"}]
    assert await voice.bridge_enter("acp-1") == "unchanged"
    assert await voice.bridge_exit() == "bridge_off"
    assert runtime.state.bridge is None and runtime.state.bridge_label == ""
    runtime.session.say.assert_called_with(voice.cfg["phrases"]["exit"])
    assert events(runtime, "BRIDGE_CHANGED")[-1] == {"active": False, "session": None}
    assert await voice.bridge_exit() == "unchanged"
    assert await AcpVoice(client(sessions=[]), runtime).bridge_enter(None) == "no_session"


@pytest.mark.asyncio
async def test_bridge_is_published_as_a_participant_attribute_for_the_desktop_app():
    runtime, _ = make_runtime()
    voice = AcpVoice(client(), runtime)
    await voice.bridge_enter(None)
    attrs = voice.room.local_participant.set_attributes
    attrs.assert_awaited_with({"eurus.bridge": "acp-1", "eurus.bridge.label": "pagos"})
    await voice.bridge_exit()
    attrs.assert_awaited_with({"eurus.bridge": "", "eurus.bridge.label": ""})
    attrs.side_effect = RuntimeError("room closed")  # cosmetic: the bridge still works
    assert await voice.bridge_enter(None) == "bridge_on"


@pytest.mark.asyncio
async def test_bridged_turns_are_routed_without_the_model():
    runtime, _ = make_runtime()
    busy = {"on": False}
    room = client(busy=busy)
    voice = AcpVoice(room, runtime)
    assert await voice.route_turn("hola") == "hola"  # no bridge: untouched
    await voice.bridge_enter(None)
    assert await voice.route_turn("añade tests al módulo de pagos") is None
    sent = sends(room)[-1]
    assert sent["session"] == "acp-1" and sent["waitForResponse"] is False
    assert sent["message"] == "añade tests al módulo de pagos"  # verbatim, no prefix
    assert runtime.state.messages == []  # only the agent's panel keeps it
    assert await voice.route_turn("Eurus, qué hora es") == "qué hora es"
    assert await voice.route_turn("Ok, Euros vuelve") == "vuelve"
    assert len(sends(room)) == 1
    voice.pending["r1"] = object()  # a permission question always goes to the model
    assert await voice.route_turn("sí, adelante") == "sí, adelante"
    voice.pending.clear()
    busy["on"] = True
    runtime.session.say.reset_mock()
    assert await voice.route_turn("y documenta") is None
    assert waiting(voice) == {"acp-1": ["y documenta"]}
    runtime.session.say.assert_not_called()  # no fixed "busy"
    runtime.session.generate_reply.assert_not_called()
    # leaving while the agent is busy does not wait for it
    assert await voice.route_turn("Eurus, vuelve al modo normal") == "vuelve al modo normal"
    with pytest.raises(acp_rpc.StopResponse):
        await voice._bridge("exit")
    assert runtime.state.bridge is None
    assert await voice._bridge("exit") == "Already in that mode."


@pytest.mark.asyncio
async def test_turned_on_by_hand_only_phrases_begun_after_it_reach_the_agent():
    runtime, _ = make_runtime()
    room = client()
    voice = AcpVoice(room, runtime)
    voice._on_user_state(SimpleNamespace(new_state="speaking"))  # a video was playing
    await voice.bridge_enter(None, fresh=True)
    assert await voice.route_turn("medalla de oro en el hielo") is None and sends(room) == []
    voice._on_user_state(SimpleNamespace(new_state="speaking"))
    assert await voice.route_turn("hola") is None
    assert [s["message"] for s in sends(room)] == ["hola"]


@pytest.mark.asyncio
async def test_bridged_reply_is_spoken_as_is_clean_and_capped():
    runtime, _ = make_runtime()
    voice = AcpVoice(client(), runtime)
    await voice.bridge_enter(None)
    runtime.session.say.reset_mock()
    long = "Listo, **añadí** tres tests en `tests/pay.py`.\n```py\nassert 1\n```\n" + "Más. " * 300
    await voice.acp_response(rpc({"session": "acp-1", "turnId": "t1", "response": long}))
    await settle(voice)
    runtime.session.generate_reply.assert_not_called()
    spoken = runtime.session.say.call_args.args[0]
    assert spoken.startswith("Listo, añadí tres tests en tests/pay.py.")
    assert "`" not in spoken and "**" not in spoken and "[ref" not in spoken
    assert spoken.endswith(voice.cfg["phrases"]["more"])
    assert len(spoken) < voice.cfg["spoken_cap"] + len(voice.cfg["phrases"]["more"]) + 10
    assert voice.notices == {} and stages(runtime)[-1] == "spoken"
    # the agent's reply, not Eurus': out of its history and transcript
    runtime.agent.update_chat_ctx.assert_not_awaited()
    assert runtime.session.say.call_args.kwargs == {"add_to_chat_ctx": False}
    await voice.acp_response(rpc({"session": "acp-1", "turnId": "t2", "response": ""}))
    await settle(voice)
    assert runtime.session.say.call_args.args[0] == voice.cfg["phrases"]["empty"]


@pytest.mark.asyncio
async def test_other_session_reply_is_summarized_while_bridged():
    runtime, _ = make_runtime()
    voice = AcpVoice(client(), runtime)
    await voice.bridge_enter(None)
    runtime.session.say.reset_mock()
    await voice.acp_response(rpc({"session": "acp-2", "turnId": "t1", "response": "Hecho."}))
    await settle(voice)
    runtime.session.say.assert_not_called()
    assert "Hecho." in told(runtime)


def test_agent_turn_hook_routes_through_the_bridge():
    from eurus.agent.agent import EurusVoiceAgent

    agent = EurusVoiceAgent.__new__(EurusVoiceAgent)
    agent.registry = make_runtime()[0].agent.registry
    agent.acp = SimpleNamespace(
        route_turn=AsyncMock(return_value=None), direct_note=lambda **_: None
    )
    heard = []
    agent.on_turn = heard.append
    message = llm.ChatMessage(role="user", content=["añade tests"])
    with pytest.raises(acp_rpc.StopResponse):
        asyncio.run(agent.on_user_turn_completed(None, message))
    assert heard == [False]  # the agent's: the client does not show it in Eurus' conversation
    agent.acp.route_turn = AsyncMock(return_value="qué hora es")
    message = llm.ChatMessage(role="user", content=["Eurus, qué hora es"])
    asyncio.run(agent.on_user_turn_completed(None, message))
    assert message.content == ["qué hora es"]
    assert heard == [False, True]
    agent.acp = None
    asyncio.run(agent.on_user_turn_completed(None, message))  # no bridge support: no-op


@pytest.mark.asyncio
async def test_direct_mode_never_calls_the_model():
    runtime, _ = make_runtime()
    voice = AcpVoice(client(), runtime)
    # typed straight to the panel: the reply stays there, Eurus is not woken for it
    typed = {"session": "acp-1", "turnId": "direct-1", "response": "Hecho el fix."}
    reply = json.loads(
        await voice.acp_response(rpc({**typed, "direct": True, "message": "arregla"}))
    )
    assert reply == {"ok": True, "direct": True}
    await voice.bridge_enter(None)
    assert voice.takes("añade tests") and not voice.takes("Eurus, qué hora es")
    await voice.route_turn("añade tests")
    await voice.acp_response(rpc({"session": "acp-1", "turnId": "t1", "response": "Añadidos."}))
    await settle(voice)
    runtime.session.generate_reply.assert_not_called()
    runtime.agent.update_chat_ctx.assert_not_awaited()  # the bridged reply is the agent's
    assert voice.notices == {}
    await voice.bridge_exit()
    assert not voice.takes("añade tests")


# -- direct mode, live: the answer while it is written, and the words that cut it ---------------


class LiveCore:
    """The ACP host: `emit` sends what it sends to the viewers."""

    def __init__(self):
        self.voice, self.listeners, self.on_connect, self.calls = False, [], [], []
        self.state = {}

    def keep_alive(self):
        pass

    async def call(self, op, **args):
        self.calls.append((op, args))
        return self.state if op == "attach" else {}

    def emit(self, ev="update", turn="t1", **kw):
        for listener in self.listeners:
            result = listener({"ev": ev, "id": "acp-1", "sub": "voice", "turnId": turn, **kw})
            if asyncio.iscoroutine(result):
                result.close()

    def write(self, *chunks, turn="t1"):
        for text in chunks:
            content = {"type": "text", "text": text}
            self.emit(
                turn=turn, update={"sessionUpdate": "agent_message_chunk", "content": content}
            )

    def tool(self, title="npm test"):
        self.emit(update={"sessionUpdate": "tool_call", "title": title})


class Playing(FakeHandle):
    """Speech that plays the stream it was given."""

    def __init__(self, stream):
        super().__init__()
        self.heard = []
        self.task = asyncio.create_task(self.play(stream))

    async def play(self, stream):
        if isinstance(stream, str):
            self.heard.append(stream)
        else:
            async for chunk in stream:
                self.heard.append(chunk)

    def interrupt(self):
        self.interrupted = True
        self.task.cancel()

    async def wait_for_playout(self):
        await asyncio.wait([self.task])


async def bridged(judge=None, **cfg):
    runtime, _ = make_runtime()
    busy, core = {}, LiveCore()
    room = client(busy=busy)
    voice = AcpVoice(room, runtime, core=core)
    voice.cfg.update(cfg)
    voice.live.judge = judge
    registered(voice)
    await voice.bridge_enter(None)
    await ticks()
    spoken = []

    def say(text, **kwargs):
        assert kwargs == {"add_to_chat_ctx": False}  # the agent's, never in Eurus' history
        spoken.append(Playing(text))
        return spoken[-1]

    runtime.session.say = say
    return SimpleNamespace(
        runtime=runtime, voice=voice, core=core, room=room, busy=busy, spoken=spoken
    )


async def ticks():
    for _ in range(30):
        await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_direct_mode_speaks_the_answer_while_it_is_written_and_only_once():
    w = await bridged()
    assert ("attach", {"id": "acp-1", "sub": "voice"}) in w.core.calls
    w.core.write("Miro ", "el login.")
    await ticks()
    assert w.spoken[0].heard == ["Miro ", "el login."] and not w.spoken[0].task.done()
    w.core.tool()  # the message ends here: a permission could be asked now
    await ticks()
    assert w.spoken[0].task.done()
    w.core.write("Listo", ".\n`", "``py\nx = 1\n", "```\n", "| a |", " b |\n", "Fin.")
    w.core.emit("turn_ended")
    await ticks()
    assert "".join(w.spoken[1].heard) == "Listo.\nFin."
    await w.voice.acp_response(reply("acp-1", "t1", "Listo.\nFin."))
    await ticks()
    assert len(w.spoken) == 2 and w.voice.notices == {}
    w.runtime.agent.update_chat_ctx.assert_not_awaited()  # nor in Eurus' history
    # typed in the panel, or without a turn (an older host, a replay): as before
    w.core.write("No se lee.", turn="direct-1")
    w.core.write("Tampoco.", turn=None)
    await ticks()
    assert len(w.spoken) == 2
    await w.voice.bridge_exit(quiet=True)
    await ticks()
    assert w.core.calls[-1] == ("detach", {"id": "acp-1", "sub": "voice"})


@pytest.mark.asyncio
async def test_a_turn_that_fails_after_speaking_only_adds_the_error():
    w = await bridged()
    w.core.write("Ya cambié el login.")
    w.core.emit("turn_ended", error="se cayó")
    await ticks()
    end = {"session": "acp-1", "turnId": "t1", "stopReason": "error"}
    await w.voice.acp_response(rpc({**end, "response": "Ya cambié el login.\n\nError: se cayó"}))
    await ticks()
    assert [s.heard for s in w.spoken] == [["Ya cambié el login."], ["Error: se cayó"]]


@pytest.mark.asyncio
@pytest.mark.parametrize("spoken", [True, False])
async def test_a_question_the_agent_asked_aloud_is_not_asked_again(spoken):
    w = await bridged()
    w.runtime.agent.base_tools = []
    if spoken:
        w.core.write("¿Reinicio el agente?\n")
    w.core.write('```eurus-card\n{"kind": "choice"}\n```')
    card = {"kind": "choice", "title": "¿Reinicio?", "options": [{"id": "a", "label": "Sí"}]}
    request = {"id": "q1", "kind": "question", "session": "acp-1", "turn": "t1", "card": card}
    await w.voice._on_core_event({"ev": "request", "request": request})
    w.core.emit("turn_ended")
    for _ in range(3):
        await ticks()
        await asyncio.sleep(0.01)
    assert w.runtime.session.generate_reply.called is not spoken
    assert w.voice.questions.open["q1"].asked  # still open for the answer
    if spoken:
        assert w.voice.queue.entries == []  # and it holds nothing back


@pytest.mark.asyncio
async def test_a_long_answer_stops_at_a_sentence_and_offers_the_rest():
    w = await bridged(spoken_cap=20)
    w.core.write("Una frase corta. ", "Otra frase más larga", " que termina. ", "Y sobra", " esto.")
    w.core.emit("turn_ended")
    await ticks()
    more = w.voice.cfg["phrases"]["more"]
    assert (
        "".join(w.spoken[0].heard) == f"Una frase corta. Otra frase más larga que termina. {more}"
    )


@pytest.mark.asyncio
async def test_the_user_cuts_one_message_not_the_ones_after_it():
    w = await bridged()
    w.core.write("Uno.")
    await ticks()
    w.spoken[0].interrupt()
    await ticks()
    w.core.write(" Dos.")
    await ticks()
    assert len(w.spoken) == 1
    w.core.tool()
    w.core.write("Tres.")
    w.core.emit("turn_ended")
    await ticks()
    assert w.spoken[1].heard == ["Tres."]


@pytest.mark.asyncio
async def test_entering_in_the_middle_of_a_message_reads_it_whole_at_the_end():
    w = await bridged()
    w.core.state = {"busy": True}
    await w.voice.live.follow("acp-1")
    w.core.write("a medias.")
    w.core.emit("turn_ended")
    await w.voice.acp_response(reply("acp-1", "t1", "Iba a medias."))
    await ticks()
    assert [s.heard for s in w.spoken] == [["Iba a medias."]]


@pytest.mark.asyncio
async def test_words_over_a_running_turn_cut_it_only_when_the_model_says_so():
    asked, verdicts = [], [asyncio.Future(), asyncio.Future(), asyncio.Future()]

    async def cuts(text, work):
        asked.append((text, work))
        return await verdicts[len(asked) - 1]

    w = await bridged(SimpleNamespace(cuts=cuts, warm=AsyncMock(), close=AsyncMock()))
    w.busy["on"] = True
    said = {"type": "text", "text": "arregla el login"}
    w.core.emit(update={"sessionUpdate": "user_message_chunk", "content": said}, turn=None)
    w.core.tool("rm -r build")
    await w.voice.route_turn("y la hora")
    await ticks()
    await w.voice.route_turn("no, para")  # cancels the first evaluation
    await ticks()
    assert verdicts[0].cancelled() and asked[1][0] == "y la hora\nno, para"
    assert asked[1][1] == "arregla el login\nCurrent step: rm -r build"
    w.voice.cancel_turn = AsyncMock()
    verdicts[1].set_result(True)
    await ticks()
    w.voice.cancel_turn.assert_awaited_once_with("acp-1")
    w.busy["on"] = False
    w.core.emit("turn_ended", stopReason="cancelled")
    end = {"session": "acp-1", "turnId": "t1", "response": "", "stopReason": "cancelled"}
    await w.voice.acp_response(rpc(end))
    assert "no, para" in sends(w.room)[-1]["message"] and waiting(w.voice) == {}
    # the end of the turn cancels the evaluation
    w.busy["on"] = True
    await w.voice.route_turn("para")
    await ticks()
    w.core.emit("turn_ended", turn="t2")
    await ticks()
    assert verdicts[2].cancelled() and w.voice.cancel_turn.await_count == 1
    assert w.spoken == []  # nothing fixed is ever said


# -- stale notices: bridged replies, user turns during a reading, closed panels ----------------


async def listen(voice, runtime):
    runtime.session.agent_state = "listening"
    voice._on_state(SimpleNamespace(new_state="listening"))
    await settle(voice)


async def playing(voice):
    """Wait until the drain task is blocked on the playout of a held handle."""
    for _ in range(50):
        if voice.queue.playing:
            return
        await asyncio.sleep(0)
    raise AssertionError("nothing is playing")


def held():
    """A runtime whose speech plays until the test releases it."""
    handle = FakeHandle()
    runtime, _ = make_runtime(agent_state="speaking", handle=handle)
    handle.released.clear()
    return runtime, handle


def reply(session, turn, text):
    return rpc({"session": session, "turnId": turn, "response": text})


@pytest.mark.asyncio
async def test_bridged_reply_replaces_the_one_still_waiting():
    runtime, _ = make_runtime(agent_state="speaking")
    voice = AcpVoice(client(), runtime)
    await voice.bridge_enter(None)
    runtime.session.say.reset_mock()
    await voice.acp_response(reply("acp-1", "t1", "Primera."))
    await voice.acp_response(reply("acp-1", "t2", "Segunda."))
    assert stages(runtime) == ["received", "dropped", "received"]
    await listen(voice, runtime)
    runtime.session.say.assert_called_once_with("Segunda.", add_to_chat_ctx=False)
    assert voice.notices == {}


@pytest.mark.asyncio
async def test_interrupted_bridged_reply_is_dropped_and_the_next_one_reads_alone():
    handle = FakeHandle(interrupted=True)
    runtime, _ = make_runtime(handle=handle)
    voice = AcpVoice(client(), runtime)
    await voice.bridge_enter(None)
    runtime.session.say.reset_mock()
    await voice.acp_response(reply("acp-1", "t1", "Vieja respuesta."))
    await settle(voice)
    assert stages(runtime)[-1] == "dropped" and voice.notices == {}
    await listen(voice, runtime)
    assert runtime.session.say.call_count == 1  # not read again
    handle.interrupted = False
    await voice.acp_response(reply("acp-1", "t2", "Nueva."))
    await settle(voice)
    assert runtime.session.say.call_args.args[0] == "Nueva."


@pytest.mark.asyncio
async def test_other_session_reply_does_not_replace_the_bridged_one():
    runtime, _ = make_runtime(agent_state="speaking")
    voice = AcpVoice(client(), runtime)
    await voice.bridge_enter(None)
    await voice.acp_response(reply("acp-1", "t1", "Puenteada."))
    await voice.acp_response(reply("acp-2", "t2", "Otra."))
    assert set(voice.notices) == {("acp-1", "t1"), ("acp-2", "t2")}
    assert "dropped" not in stages(runtime)


@pytest.mark.asyncio
async def test_voice_message_during_a_notice_drops_it_for_good():
    runtime, handle = held()
    voice = AcpVoice(make_room(), runtime)
    await voice.acp_response(reply("acp-1", "t1", "Hecho."))
    runtime.session.agent_state = "listening"
    voice._on_state(SimpleNamespace(new_state="listening"))
    await playing(voice)
    voice._on_transcript(SimpleNamespace(is_final=True))
    handle.interrupted = True
    handle.released.set()
    await settle(voice)
    assert stages(runtime)[-1] == "dropped" and voice.notices == {}
    await listen(voice, runtime)
    assert runtime.session.generate_reply.call_count == 1
    # a reply that arrives after the drop is read alone
    handle.interrupted = False
    await voice.acp_response(reply("acp-1", "t2", "Otra cosa."))
    await settle(voice)
    text = told(runtime)
    assert "Otra cosa." in text and "Hecho." not in text


@pytest.mark.asyncio
async def test_text_message_during_a_notice_drops_it_without_cutting_audio():
    runtime, handle = held()
    voice = AcpVoice(make_room(), runtime)
    await voice.acp_response(reply("acp-1", "t1", "Hecho."))
    runtime.session.agent_state = "listening"
    voice._on_state(SimpleNamespace(new_state="listening"))
    await playing(voice)
    assert await voice.route_turn("¿y el otro?") == "¿y el otro?"
    handle.released.set()  # not interrupted
    await settle(voice)
    assert stages(runtime)[-1] == "dropped" and voice.notices == {}


@pytest.mark.asyncio
async def test_message_during_a_batch_drops_every_notice_in_it():
    runtime, handle = held()
    voice = AcpVoice(make_room(), runtime)
    for turn in ("t1", "t2", "t3"):
        await voice.acp_response(reply("acp-1", turn, f"Tarea {turn}."))
    runtime.session.agent_state = "listening"
    voice._on_state(SimpleNamespace(new_state="listening"))
    await playing(voice)
    voice._on_transcript(SimpleNamespace(is_final=True))
    handle.interrupted = True
    handle.released.set()
    await settle(voice)
    assert stages(runtime).count("dropped") == 3 and voice.notices == {}
    runtime.session.generate_reply.assert_called_once()


@pytest.mark.asyncio
async def test_notice_read_in_full_stays_spoken_after_a_later_message():
    runtime, _ = make_runtime()
    voice = AcpVoice(make_room(), runtime)
    await voice.acp_response(reply("acp-1", "t1", "Hecho."))
    await settle(voice)
    voice._on_transcript(SimpleNamespace(is_final=True))
    await listen(voice, runtime)
    assert stages(runtime) == ["received", "spoken"] and voice.notices == {}
    runtime.session.generate_reply.assert_called_once()


@pytest.mark.asyncio
async def test_closed_panel_notices_and_outbox_are_dropped():
    sessions = [{"session": "acp-1"}, {"session": "acp-2"}]
    runtime, _ = make_runtime(agent_state="speaking")
    voice = AcpVoice(client(sessions=sessions, busy={"on": True}), runtime)  # outbox stays
    await voice.outbox.add("acp-2", "pendiente")
    await voice.acp_response(reply("acp-1", "t1", "Abierta."))
    await voice.acp_response(reply("acp-2", "t2", "Cerrada."))
    sessions.pop()  # the user closes acp-2 before the safe moment
    await listen(voice, runtime)
    text = told(runtime)
    assert "Abierta." in text and "Cerrada." not in text
    assert "acp-2" not in waiting(voice)
    dropped = [e for e in events(runtime, "CODE_AGENT_OUTBOX") if e["stage"] == "dropped"]
    assert dropped == [
        {"stage": "dropped", "session": "acp-2", "id": "q1", "text": "pendiente", "reason": "check"}
    ]
    turn_done = events(runtime, "CODE_AGENT_TURN_DONE")
    assert {"stage": "dropped", "turnId": "t2"}.items() <= next(
        e for e in turn_done if e["stage"] == "dropped"
    ).items()


@pytest.mark.asyncio
async def test_closed_bridged_panel_reply_is_never_read():
    sessions = [{"session": "acp-1", "isActive": True}]
    runtime, _ = make_runtime(agent_state="speaking")
    voice = AcpVoice(client(sessions=sessions), runtime)
    await voice.bridge_enter(None)
    runtime.session.say.reset_mock()
    await voice.acp_response(reply("acp-1", "t1", "Respuesta."))
    sessions.clear()
    await listen(voice, runtime)
    assert runtime.state.bridge is None
    said = [c.args[0] for c in runtime.session.say.call_args_list]
    assert "Respuesta." not in said and stages(runtime)[-1] == "dropped"
    runtime.session.generate_reply.assert_not_called()


@pytest.mark.asyncio
async def test_closed_panel_cleanup_keeps_unknown_subagents_and_failed_listing():
    runtime, _ = make_runtime(agent_state="speaking")
    voice = AcpVoice(client(sessions=[]), runtime)
    await voice.acp_tool_call(rpc({"kind": "subagent_started", "title": "revisor"}))
    await voice.acp_response(rpc({"response": "Sin sesión."}))  # old client: "unknown"
    await listen(voice, runtime)
    text = told(runtime)
    assert "revisor" in text and "Sin sesión." in text
    # the client fails to list: nothing is dropped
    runtime, _ = make_runtime(agent_state="speaking")
    room = make_room()
    room.local_participant.perform_rpc = AsyncMock(side_effect=TimeoutError())
    voice = AcpVoice(room, runtime)
    await voice.acp_response(reply("acp-9", "t1", "Hecho."))
    await listen(voice, runtime)
    assert stages(runtime) == ["received", "spoken"]


# -- cancelling a turn ------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cancelled_turn_is_recorded_but_never_announced_nor_flushes_the_outbox():
    runtime, _ = make_runtime()
    room = client()
    voice = AcpVoice(room, runtime)
    await queue(voice, "acp-1", "uno", "dos")
    cancelled = {**NOTICE, "response": "a medias", "stopReason": "cancelled"}
    assert json.loads(await voice.acp_response(rpc(cancelled)))["cancelled"] is True
    await settle(voice)
    runtime.session.generate_reply.assert_not_called()
    runtime.session.say.assert_not_called()
    (event,) = events(runtime, "CODE_AGENT_TURN_DONE")
    assert event["stage"] == "received" and event["stopReason"] == "cancelled"
    assert event["response"] == "a medias"
    assert voice.notices == {} and waiting(voice) == {"acp-1": ["uno", "dos"]}
    assert sends(room) == []


@pytest.mark.asyncio
async def test_continue_after_cancel_carries_the_outbox_in_one_message():
    runtime, _ = make_runtime()
    room = client()
    voice = AcpVoice(room, runtime)
    await queue(voice, "acp-1", "uno", "dos")
    assert await voice.send("acp-1", "continúa") == "sent"
    assert sends(room)[-1]["message"] == f"{HEADER}\n1. uno\n2. dos\n3. continúa"
    assert waiting(voice) == {} and stages(runtime, "CODE_AGENT_OUTBOX")[-1] == "sent"


@pytest.mark.asyncio
async def test_wrapped_send_tool_carries_the_outbox_of_the_active_panel():
    from livekit.agents.llm import ToolContext

    runtime, _ = make_runtime()
    voice = AcpVoice(client(), runtime)
    await queue(voice, "acp-1", "uno")
    seen = []
    schema = {"name": "acp_send", "description": "d", "parameters": {"type": "object"}}

    async def raw_send(raw_arguments: dict) -> str:
        seen.append(raw_arguments)
        return json.dumps({"success": True, "session": "acp-1", "turnId": "t"})

    send = ToolContext(voice.wrap_tools([function_tool(raw_send, raw_schema=schema)]))
    await send.function_tools["acp_send"](raw_arguments={"message": "continúa"})
    message = f"{HEADER}\n1. uno\n2. continúa"
    assert seen == [{"message": message, "session": "acp-1"}] and waiting(voice) == {}


@pytest.mark.asyncio
async def test_cancel_tool_targets_the_busy_panel_and_skips_idle_ones():
    from livekit.agents.llm import ToolContext

    runtime, _ = make_runtime()
    panels = [{"session": "acp-1", "isActive": True, "busy": True}, {"session": "acp-2"}]
    voice = AcpVoice(client(sessions=panels), runtime)
    seen = []
    schema = {"name": "acp_cancel", "description": "d", "parameters": {"type": "object"}}

    async def raw_cancel(raw_arguments: dict) -> str:
        seen.append(raw_arguments)
        return json.dumps({"success": True})

    tools = ToolContext(voice.wrap_tools([function_tool(raw_cancel, raw_schema=schema)]))
    cancel = tools.function_tools["acp_cancel"]
    assert json.loads(await cancel(raw_arguments={})) == {"success": True, "queued": 0}
    idle = json.loads(await cancel(raw_arguments={"session": "acp-2"}))
    assert idle == {"success": False, "error": "idle"}
    runtime.state.bridge = "acp-1"  # bridged: the bridged session, and the bridge stays
    await cancel(raw_arguments={})
    assert seen == [{"session": "acp-1"}, {"session": "acp-1"}] and runtime.state.bridge == "acp-1"


@pytest.mark.asyncio
async def test_notices_name_each_session_by_project_and_agent():
    runtime, _ = make_runtime()
    panels = [
        {"session": "acp-1", "cwd": "/w/pagos", "profileName": "claude", "isActive": True},
        {"session": "acp-2", "cwd": "/w/web", "profileName": "Hermes"},
    ]
    voice = AcpVoice(client(sessions=panels), runtime)
    runtime.session.agent_state = "speaking"
    for sid in ("acp-1", "acp-2"):
        await voice.acp_response(rpc({"session": sid, "turnId": "t", "response": "ok"}))
    runtime.session.agent_state = "listening"
    voice._on_state(SimpleNamespace(new_state="listening"))
    await settle(voice)
    instructions = told(runtime)
    tag = acp_rpc.UPDATE_TAG
    assert f"{tag} pagos · claude: ok" in instructions
    assert f"{tag} web · Hermes: ok" in instructions


# -- autonomous replies in the notice turn --------------------------------------------------

QUESTION = {"session": "acp-1", "turnId": "turn-7", "response": "¿Uso pytest o unittest?"}
SEND_SCHEMA = {"name": "acp_send", "description": "d", "parameters": {"type": "object"}}


def wrapped_send(voice, result=None):
    from livekit.agents.llm import ToolContext

    sent = []

    async def raw_send(raw_arguments: dict) -> str:
        sent.append(raw_arguments)
        return json.dumps(result or {"success": True})

    tools = ToolContext(voice.wrap_tools([function_tool(raw_send, raw_schema=SEND_SCHEMA)]))
    return tools.function_tools["acp_send"], sent


async def notice_reply(voice, runtime, notice=QUESTION):
    await voice.acp_response(rpc(notice))
    await settle(voice)
    return runtime.session.generate_reply.call_args.kwargs


@pytest.mark.asyncio
async def test_auto_reply_opens_tools_in_the_notice_turn():
    runtime, _ = make_runtime()
    kwargs = await notice_reply(AcpVoice(make_room(), runtime), runtime)
    assert "tool_choice" not in kwargs
    assert "acp_send" in kwargs["instructions"] and "pytest o unittest" in told(runtime)


@pytest.mark.asyncio
async def test_auto_reply_off_keeps_the_notice_turn_without_tools():
    runtime, _ = make_runtime()
    voice = AcpVoice(make_room(), runtime, code_agents=NO_AUTO_REPLY)
    kwargs = await notice_reply(voice, runtime)
    assert kwargs["tool_choice"] == "none" and "acp_send" not in kwargs["instructions"]


@pytest.mark.asyncio
async def test_reply_limit_closes_tools_until_the_user_speaks():
    runtime, _ = make_runtime()
    voice = AcpVoice(make_room(), runtime)
    voice.auto_replies["acp-1"] = 4  # the default limit
    assert (await notice_reply(voice, runtime))["tool_choice"] == "none"
    voice._on_transcript(SimpleNamespace(is_final=False))
    assert voice.auto_replies == {"acp-1": 4}  # interim transcripts do not count
    voice._on_transcript(SimpleNamespace(is_final=True))
    assert voice.auto_replies == {}
    again = {**QUESTION, "turnId": "turn-8"}
    assert "tool_choice" not in await notice_reply(voice, runtime, again)


@pytest.mark.asyncio
async def test_typed_turn_and_reset_context_clear_the_count():
    runtime, _ = make_runtime()
    voice = AcpVoice(make_room(), runtime)
    voice.auto_replies["acp-1"] = 2
    assert await voice.route_turn("hola") == "hola"
    assert voice.auto_replies == {}
    voice.auto_replies["acp-1"] = 1
    await voice.clear()
    assert voice.auto_replies == {}


@pytest.mark.asyncio
async def test_bridged_session_never_opens_tools():
    runtime, _ = make_runtime()
    runtime.state.bridge = "acp-1"
    voice = AcpVoice(make_room(), runtime)
    await voice.acp_response(rpc(QUESTION))
    await settle(voice)
    runtime.session.say.assert_called_once()
    runtime.session.generate_reply.assert_not_called()
    assert voice._eligible([acp_rpc.Notice("acp-1", "turn-7", "x")]) == {}


@pytest.mark.asyncio
async def test_send_in_the_notice_turn_counts_and_emits_the_auto_reply():
    runtime, _ = make_runtime()
    held = FakeHandle()  # playout stays open while the model "calls" the tool
    runtime.session.generate_reply.return_value = held
    voice = AcpVoice(make_room(), runtime)
    send, sent = wrapped_send(voice)
    await voice.acp_response(rpc(QUESTION))
    for _ in range(6):
        await asyncio.sleep(0)
    assert voice._answerable == {"acp-1": "turn-7"}

    reply = json.loads(await send(raw_arguments={"session": "acp-1", "message": "pytest"}))
    assert reply == {"success": True} and voice.auto_replies == {"acp-1": 1}
    emitted = [
        c.args[1] for c in runtime.bus.emit.call_args_list if c.args[0] == "CODE_AGENT_AUTO_REPLY"
    ]
    assert emitted == [{"session": "acp-1", "turnId": "turn-7", "text": "pytest"}]
    # another session is not an answer to this notice
    other = json.loads(await send(raw_arguments={"session": "acp-9", "message": "x"}))
    assert other == {"success": False, "error": "auto_reply_not_allowed"}
    # a second send in the same turn still respects the limit
    voice.auto_replies["acp-1"] = 4
    capped = json.loads(await send(raw_arguments={"session": "acp-1", "message": "y"}))
    assert capped == {"success": False, "error": "auto_reply_limit"}
    assert [a["message"] for a in sent] == ["pytest"]

    held.released.set()
    await settle(voice)
    assert voice._answerable is None
    # outside a notice turn the send is the user's: not counted, no event
    voice.auto_replies.clear()
    await send(raw_arguments={"session": "acp-1", "message": "z"})
    assert voice.auto_replies == {} and len(emitted) == 1


@pytest.mark.asyncio
async def test_failed_send_in_the_notice_turn_is_not_counted():
    runtime, _ = make_runtime()
    held = FakeHandle()
    runtime.session.generate_reply.return_value = held
    voice = AcpVoice(make_room(), runtime)
    send, _ = wrapped_send(voice, {"success": False, "error": "no_session"})
    await voice.acp_response(rpc(QUESTION))
    for _ in range(6):
        await asyncio.sleep(0)
    await send(raw_arguments={"session": "acp-1", "message": "pytest"})
    assert voice.auto_replies == {} and stages(runtime, "CODE_AGENT_AUTO_REPLY") == []
    held.released.set()
    await settle(voice)


@pytest.mark.asyncio
async def test_reset_phrase_while_bridged_goes_to_the_agent_not_the_model():
    runtime, _ = make_runtime()
    runtime.state.reset_requested = False
    voice = AcpVoice(client(busy={"on": False}), runtime)
    await voice.bridge_enter(None)
    assert await voice.route_turn("empecemos de cero") is None  # sent to the code agent
    assert runtime.state.reset_requested is False and not runtime.state.messages


@pytest.mark.asyncio
async def test_history_keeps_only_the_latest_update_of_each_open_session():
    sessions = [{"session": "acp-1"}, {"session": "acp-2"}]
    runtime, _ = make_runtime()

    async def update(ctx):
        runtime.agent.chat_ctx = ctx

    runtime.agent.update_chat_ctx.side_effect = update
    voice = AcpVoice(client(sessions=sessions), runtime, code_agents=NO_AUTO_REPLY)

    def stored():
        texts = [i.text_content for i in runtime.agent.chat_ctx.items]
        return [t for t in texts if acp_rpc.UPDATE_TAG in t]

    for session, turn, text in [
        ("acp-1", "t1", "Sigue trabajando."),
        ("acp-2", "t2", "Otra sesión."),
        ("acp-1", "t3", "Terminó."),
    ]:
        await voice.acp_response(reply(session, turn, text))
        await settle(voice)
    # the old acp-1 update is only its line of the index: it cannot compete with the new one
    old, other, new = stored()
    assert "ya dicho" in old and "ya dicho" not in other + new
    assert "Otra sesión." in other and "Terminó." in new
    sessions.pop()  # the user closes acp-2: its update is a line too
    await voice._listing()
    assert ["ya dicho" in t for t in stored()] == [True, True, False]


def keeping(runtime):
    """The agent of `make_runtime` with a history that really changes."""

    async def update(ctx):
        runtime.agent.chat_ctx = ctx

    runtime.agent.update_chat_ctx.side_effect = update
    return lambda: [
        i.text_content for i in runtime.agent.chat_ctx.items if acp_rpc.UPDATE_TAG in i.text_content
    ]


@pytest.mark.asyncio
async def test_spoken_notice_becomes_index_and_a_cut_one_stays_whole():
    from eurus.agent.tool_search import STALE_LIMIT, index_told
    from eurus.tools.recall_tool import recall

    long = "Terminó la migración. " + "detalle " * 100

    async def heard(interrupted):
        handle = FakeHandle(interrupted=interrupted)
        handle.released.set()
        runtime, _ = make_runtime(handle=handle)
        stored = keeping(runtime)
        voice = AcpVoice(make_room(), runtime, code_agents=NO_AUTO_REPLY)
        await voice.acp_response(reply("acp-1", "t1", long))
        await settle(voice)
        assert "detalle" in stored()[0]  # whole while it is told
        ctx = runtime.agent.chat_ctx.copy()
        # the rest of a batch: a long result told long ago
        ctx.items.append(llm.FunctionCall(call_id="c", name="x", arguments="{}"))
        ctx.items.append(
            llm.FunctionCallOutput(call_id="c", name="x", output="y" * STALE_LIMIT, is_error=False)
        )
        ctx.add_message(role="assistant", content="Listo.")
        ctx.add_message(role="user", content="uno")
        ctx.add_message(role="user", content="dos")
        seen = [t for i in index_told(ctx).items if (t := getattr(i, "text_content", None))]
        return voice, stored, next(t for t in seen if t.startswith(acp_rpc.UPDATE_TAG))

    _, _, line = await heard(False)
    assert "ya dicho · ref h" in line and "detalle" not in line and len(line) < 200
    assert "Terminó la migración." in await recall(None, line.rpartition("ref ")[2])
    voice, stored, line = await heard(True)
    assert "ya dicho" not in line and long.strip() in line
    await voice.queue.clear()  # never told; a newer one of the same session does not take it away
    voice.runtime.session.generate_reply.return_value.interrupted = False
    await voice.acp_response(reply("acp-1", "t2", "Otra cosa."))
    await settle(voice)
    assert len(stored()) == 2 and long.strip() in stored()[0] and "Otra cosa." in stored()[1]


@pytest.mark.asyncio
async def test_notice_instructions_once_in_the_prompt_and_not_in_each_notice():
    from eurus.adapters.livekit import question_voice
    from eurus.adapters.livekit.proactive import NOTICE_INSTRUCTIONS
    from eurus.agent.prompts import build_instructions

    prompt = " ".join(build_instructions(contexts={"code"}).split())
    for rule in (
        "one or two spoken sentences per topic",
        "report where it ended, once",
        "answer with `question_answer` giving the option and the `source`",
    ):
        assert prompt.count(rule) == 1
    runtime, _ = make_runtime()
    voice = AcpVoice(make_room(), runtime)
    for turn in ("t1", "t2"):
        await voice.acp_response(reply("acp-1", turn, "Hecho."))
        await settle(voice)
        said = runtime.session.generate_reply.call_args.kwargs["instructions"]
        assert len(said) < 400 and "spoken sentences" not in said and "«Notices»" in said
    for text in (
        NOTICE_INSTRUCTIONS,
        question_voice.QUESTION_INSTRUCTIONS,
        question_voice.FORM_INSTRUCTIONS,
    ):
        assert len(text) < 400
    assert "Questions of a code agent" in prompt and "## Notices" in prompt


@pytest.mark.asyncio
async def test_live_state_names_open_sessions_their_task_and_what_waits():
    panels = [
        {"session": "a", "cwd": "/w/web", "state": "working", "isActive": True, "task": "demo/x"},
        {"session": "b", "cwd": "/w/pagos", "state": "idle", "hidden": True},
    ]
    runtime, _ = make_runtime(agent_state="speaking")
    voice = AcpVoice(client(sessions=panels), runtime)
    assert voice.live_state() == ""
    await voice._listing()
    assert voice.live_state().splitlines() == [
        "Open code-agent sessions:",
        "- web: working, active, task demo/x",
        "- pagos: idle, panel closed",
    ]
    card = {"title": "¿Qué formato?"}
    await voice.questions.add({"id": "q", "session": "a", "card": card})
    assert voice.live_state().endswith("Waiting for the user's answer:\n- web: ¿Qué formato?")


# ─── Tool contexts (add-tool-contexts, design D9) ──────────────────────────────────────


@pytest.mark.asyncio
async def test_pending_permission_publishes_its_tools_in_the_turn_that_asks():
    from eurus.agent.agent import EurusVoiceAgent

    runtime, _ = make_runtime()
    runtime.agent = agent = EurusVoiceAgent()
    order = []
    agent.update_tools = AsyncMock(side_effect=lambda tools: order.append("tools"))
    runtime.session.generate_reply.side_effect = lambda **kw: order.append("reply") or FakeHandle()
    voice = AcpVoice(make_room(), runtime)
    agent.acp = voice
    registered(voice)
    task = asyncio.create_task(voice.request_permission(rpc(PERMISSION)))
    await settle(voice)
    assert order == ["tools", "reply"]
    published = agent.update_tools.call_args.args[0]
    assert {"permission_choose", "permission_describe"} <= {t.id for t in published}
    await voice.cancel_permission(rpc({"requestId": "r1"}))
    await task


@pytest.mark.asyncio
async def test_set_bridge_activates_code_and_a_notice_does_too():
    runtime, _ = make_runtime()
    room = make_room()
    room.local_participant.perform_rpc = AsyncMock(
        return_value=json.dumps({"sessions": [{"session": "acp-1", "cwd": "/p", "active": True}]})
    )
    voice = AcpVoice(room, runtime)
    assert await voice.bridge_enter() == "bridge_on"
    assert "code" in runtime.agent.registry.active
    # The listing that finds the session already sees it open in the core.
    assert runtime.agent.registry.last_cause == "acp_sessions"
    runtime.agent.rebuild.assert_awaited_once()
    runtime.agent.registry.reset()
    voice.register(SimpleNamespace(register_rpc_method=Mock()))
    await voice.acp_response(rpc(NOTICE))
    assert "code" in runtime.agent.registry.active
    assert runtime.agent.registry.last_cause == "acp_notice"
    await voice.clear()


@pytest.mark.asyncio
async def test_leaving_code_clears_notices_outbox_and_open_permissions():
    runtime, _ = make_runtime(agent_state="speaking")
    room = make_room()
    voice = acp_rpc.register(SimpleNamespace(register_rpc_method=Mock()), room, runtime)
    assert runtime.agent.registry.contexts["code"].on_release == voice.release
    await voice.acp_response(rpc(NOTICE))
    await voice.outbox.add("acp-1", "later")
    task = asyncio.create_task(voice.request_permission(rpc(PERMISSION)))
    await asyncio.sleep(0)
    assert voice.notices and waiting(voice) and voice.pending
    runtime.agent.registry.release({"code"}, "client_left")
    await runtime.agent.registry.apply_pending()
    assert json.loads(await task) == {"decision": "cancelled"}
    assert not voice.notices and not waiting(voice) and not voice.pending
    # Never asked (the assistant was speaking): the permission context never came in.
    assert "permission" not in runtime.agent.registry.active
    assert runtime.agent.registry.active == set()


@pytest.mark.asyncio
async def test_close_sends_to_one_session_are_logged(monkeypatch):
    from livekit.agents.llm import ToolContext

    runtime, _ = make_runtime()
    voice = AcpVoice(client(), runtime)
    schema = {"name": "acp_send", "description": "d", "parameters": {"type": "object"}}

    async def raw_send(raw_arguments: dict) -> str:
        return json.dumps({"success": True, "session": raw_arguments["session"]})

    send = ToolContext(voice.wrap_tools([function_tool(raw_send, raw_schema=schema)]))
    send = send.function_tools["acp_send"]
    warnings, clock = [], [100.0]
    monkeypatch.setattr(acp_rpc.logger, "warning", lambda *a: warnings.append(a))
    monkeypatch.setattr(acp_rpc.time, "monotonic", lambda: clock[0])
    await send(raw_arguments={"message": "a", "session": "acp-1"})
    clock[0] += 5
    await send(raw_arguments={"message": "b", "session": "acp-2"})  # other session: fine
    await send(raw_arguments={"message": "a bis", "session": "acp-1"})
    assert [w[-2:] for w in warnings] == [("a", "a bis")]
    clock[0] += acp_rpc.REPEAT_WINDOW
    await send(raw_arguments={"message": "c", "session": "acp-1"})
    assert len(warnings) == 1


# ─── Contextual approvals (add-contextual-agent-approvals) ─────────────────────────────────

PROJECTS = [
    {"session": "acp-1", "cwd": "/w/assistant", "profileName": "Claude"},
    {"session": "acp-2", "cwd": "/w/pagos", "profileName": "Claude"},
]


def ask(request_id="r1", session="acp-1", command="npm test", kind="execute", paths=(), task="x"):
    """A raw ACP permission as the desktop client relays it."""
    return {
        "requestId": request_id,
        "session": session,
        "task": task,
        "question": command,
        "options": [
            {"optionId": "once", "name": "Allow", "kind": "allow_once"},
            {"optionId": "always", "name": "Always allow", "kind": "allow_always"},
            {"optionId": "no", "name": "Reject", "kind": "reject_once"},
        ],
        "toolCall": {
            "title": command,
            "kind": kind,
            "rawInput": {"command": command},
            "locations": [{"path": p} for p in paths],
        },
    }


async def arrive(voice, payload):
    task = asyncio.create_task(voice.request_permission(rpc(payload)))
    while payload["requestId"] not in voice.pending:
        await asyncio.sleep(0)
    await settle(voice)
    return task


def prompts(runtime):
    return [c.kwargs.get("instructions", "") for c in runtime.session.generate_reply.call_args_list]


@pytest.mark.asyncio
async def test_permission_waits_for_the_user_to_finish_and_names_project_and_task():
    runtime, _ = make_runtime()
    runtime.session.user_state = "speaking"
    voice = AcpVoice(client(PROJECTS), runtime, code_agents=NO_AUTO_REPLY)
    task = await arrive(voice, ask(task="archiva el cambio X"))
    runtime.session.generate_reply.assert_not_called()
    runtime.session.user_state = "listening"
    voice._poke()
    await settle(voice)
    [prompt] = prompts(runtime)
    assert "assistant · Claude" in prompt and "archiva el cambio X" in prompt
    assert "exact labels" not in prompt and "no means no" in prompt  # deny derived from kind
    await voice.cancel_permission(rpc({"requestId": "r1"}))
    await task


@pytest.mark.asyncio
async def test_permissions_are_asked_one_at_a_time_and_before_notices():
    runtime, _ = make_runtime()
    voice = AcpVoice(client(PROJECTS), runtime, code_agents=NO_AUTO_REPLY)
    first = await arrive(voice, ask("r1", "acp-1"))
    second = await arrive(voice, ask("r2", "acp-2"))
    await voice.acp_response(rpc(NOTICE))
    await settle(voice)
    assert len(prompts(runtime)) == 1  # only the first question
    voice._user_turn()
    assert await voice._choose("no") == "Decision sent to the code agent."
    assert json.loads(await first) == {"decision": "answered", "optionId": "no"}
    await settle(voice)
    assert len(prompts(runtime)) == 2 and "pagos · Claude" in prompts(runtime)[1]
    voice._user_turn()
    await voice._choose("no")
    await second
    await settle(voice)
    assert runtime.session.generate_reply.call_args.kwargs["tool_choice"] == "none"  # notice


@pytest.mark.asyncio
async def test_two_pending_mention_the_other_and_resolve_by_id():
    runtime, _ = make_runtime()
    voice = AcpVoice(client(PROJECTS), runtime)
    first = asyncio.create_task(voice.request_permission(rpc(ask("r1", "acp-1"))))
    second = asyncio.create_task(voice.request_permission(rpc(ask("r2", "acp-2", "make"))))
    while len(voice.pending) < 2:
        await asyncio.sleep(0)
    await settle(voice)
    assert "1 more permission" in prompts(runtime)[0]
    assert json.loads(await voice._describe(request_id="r2"))["rawInput"] == {"command": "make"}
    voice._user_turn()
    await voice._choose("no", request_id="r2")
    assert json.loads(await second) == {"decision": "answered", "optionId": "no"}
    assert not voice.pending["r1"].future.done()
    await voice.cancel_permission(rpc({"requestId": "r1"}))
    await first


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("payload", "option"),
    [
        (ask(), "always"),
        (ask(command="git push origin main"), "once"),
        (ask(command="rm -rf build/"), "once"),
        (ask(command="rm -f -r build/"), "once"),
        (ask(kind="edit", paths=["~/.zshrc"]), "once"),
        (ask(kind="move", paths=["/w/assistant/a", "/w/other/a"]), "once"),
        (ask(session=""), "once"),
    ],
)
async def test_reserved_approvals_need_the_user(payload, option):
    runtime, _ = make_runtime()
    voice = AcpVoice(client(PROJECTS), runtime)
    task = await arrive(voice, payload)
    assert (await voice._choose(option)).startswith("needs_user")
    assert not voice.pending["r1"].future.done()
    await voice.cancel_permission(rpc({"requestId": "r1"}))
    await task


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [ask(), ask(command="rm build/a.txt"), ask(kind="edit", paths=["src/a.py", "/w/assistant/b"])],
)
async def test_ordinary_approval_goes_through_and_is_logged_as_auto(payload):
    runtime, _ = make_runtime()
    voice = AcpVoice(client(PROJECTS), runtime)
    task = await arrive(voice, payload)
    assert await voice._choose("once") == "Decision sent to the code agent."
    assert json.loads(await task) == {"decision": "answered", "optionId": "once"}
    assert stages(runtime, "CODE_AGENT_PERMISSION") == ["asked", "auto_approved"]
    assert all("rawInput" not in e for e in events(runtime, "CODE_AGENT_PERMISSION"))


@pytest.mark.asyncio
async def test_push_is_approved_once_the_user_speaks():
    runtime, callbacks = make_runtime()
    voice = AcpVoice(client(PROJECTS), runtime)
    registered(voice)
    task = await arrive(voice, ask(command="git push"))
    assert (await voice._choose("once")).startswith("needs_user")
    callbacks["user_input_transcribed"](SimpleNamespace(is_final=True))  # "sí"
    await voice._choose("once")
    assert json.loads(await task) == {"decision": "answered", "optionId": "once"}
    assert stages(runtime, "CODE_AGENT_PERMISSION") == ["asked", "answered"]


@pytest.mark.asyncio
async def test_a_long_turn_is_previewed_by_its_conclusion():
    runtime, _ = make_runtime(agent_state="speaking")
    voice = AcpVoice(make_room(), runtime, code_agents=NO_AUTO_REPLY)
    response = "Ahora reviso los ajustes. " * 100 + "Listo: specs y diseño terminados."
    await voice.acp_response(rpc({**NOTICE, "response": response}))
    text = runtime.bus.emit.call_args.args[1]["response"]
    assert text.endswith("Listo: specs y diseño terminados.") and "[ref r" in text


@pytest.mark.asyncio
async def test_a_notice_wakes_eurus_until_the_usual_silence_timer():
    from eurus.application.wake import ASLEEP, AWAKE, WakeState

    clock = SimpleNamespace(now=0.0)
    runtime, callbacks = make_runtime(agent_state="speaking")
    runtime.wake = wake = WakeState(clock=lambda: clock.now)
    voice = AcpVoice(make_room(), runtime, code_agents=NO_AUTO_REPLY)
    await voice.acp_response(rpc(NOTICE))
    runtime.session.agent_state = "listening"
    voice._on_state(SimpleNamespace(new_state="listening"))
    await settle(voice)
    assert stages(runtime) == ["received", "spoken"] and wake.state == AWAKE
    clock.now += 119
    wake.tick()
    assert wake.state == AWAKE and wake.accepts_turn("sí, gracias")
    clock.now += 121
    wake.tick()
    assert wake.state == ASLEEP


# -- a turn whose results its queued follow-up restates ----------------------------------------


async def _turn_end_with_a_queued_follow_up(busy_after=False):
    runtime, _ = make_runtime()
    busy = {"on": True}
    room = client(busy=busy)
    voice = AcpVoice(room, runtime, code_agents=NO_AUTO_REPLY)
    await voice.send("acp-1", "hazlo")  # queued: the panel is busy
    busy["on"] = busy_after
    await voice.acp_response(rpc({"session": "acp-1", "turnId": "t1", "response": "leyó 44"}))
    await settle(voice)
    return runtime, voice


@pytest.mark.asyncio
async def test_notice_waits_for_the_follow_up_turn_and_both_are_one_report():
    runtime, voice = await _turn_end_with_a_queued_follow_up()
    runtime.session.generate_reply.assert_not_called()  # held: the follow-up is running
    await voice.acp_response(rpc({"session": "acp-1", "turnId": "t2", "response": "leyó 44 otra"}))
    await settle(voice)
    runtime.session.generate_reply.assert_called_once()
    instructions = told(runtime)
    assert "leyó 44\n" in instructions and "leyó 44 otra" in instructions
    assert voice.notices == {}


@pytest.mark.asyncio
async def test_held_notice_is_spoken_when_the_follow_up_cannot_be_delivered():
    runtime, _ = await _turn_end_with_a_queued_follow_up(busy_after=True)
    runtime.session.generate_reply.assert_called_once()


@pytest.mark.asyncio
async def test_held_notice_is_spoken_when_the_follow_up_is_cancelled():
    runtime, voice = await _turn_end_with_a_queued_follow_up()
    cancelled = {"session": "acp-1", "turnId": "t2", "response": "", "stopReason": "cancelled"}
    await voice.acp_response(rpc(cancelled))
    await settle(voice)
    runtime.session.generate_reply.assert_called_once()
    assert "leyó 44" in told(runtime)


@pytest.mark.asyncio
async def test_held_notice_is_spoken_after_the_hold(monkeypatch):
    runtime, voice = await _turn_end_with_a_queued_follow_up()
    monkeypatch.setattr(acp_rpc, "NOTICE_HOLD", 0)
    voice._poke()
    await settle(voice)
    runtime.session.generate_reply.assert_called_once()


class FakeLLM:
    """`session.llm` for the notice prefetch: one streamed line per call."""

    def __init__(self):
        self.calls = 0

    def chat(self, chat_ctx):
        self.calls += 1
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def __aiter__(self):
        yield SimpleNamespace(delta=SimpleNamespace(content="El agente terminó."))


def speaking(runtime):
    speech = FakeHandle()
    speech.done = speech.released.is_set
    runtime.session.current_speech = speech
    runtime.session.llm = FakeLLM()
    return speech


@pytest.mark.asyncio
@pytest.mark.parametrize("user_spoke", [False, True])
async def test_summary_written_while_speaking_plays_unless_the_user_moved_on(user_spoke):
    runtime, _ = make_runtime()
    speech = speaking(runtime)
    voice = AcpVoice(make_room(), runtime, code_agents=NO_AUTO_REPLY)
    await voice.acp_response(rpc(NOTICE))
    for _ in range(6):
        await asyncio.sleep(0)
    assert runtime.session.llm.calls == 1  # started before the current speech ended
    if user_spoke:
        voice._user_turn()
    speech.released.set()
    voice._on_state(SimpleNamespace(new_state="listening"))
    await settle(voice)
    if user_spoke:
        runtime.session.say.assert_not_called()
        runtime.session.generate_reply.assert_called_once()
    else:
        runtime.session.say.assert_called_once_with("El agente terminó.")
        runtime.session.generate_reply.assert_not_called()


@pytest.mark.asyncio
async def test_failed_bridge_send_comes_back_to_the_model():
    runtime, _ = make_runtime()
    voice = AcpVoice(client(), runtime)
    await voice.bridge_enter(None)
    voice.send = AsyncMock(return_value="error")
    assert await voice.route_turn("añade tests", attachments=True) == "añade tests"
    voice.send.assert_awaited_once_with(runtime.state.bridge, "añade tests", attachments=True)


def build_client(calls):
    async def perform_rpc(**kw):
        payload = json.loads(kw["payload"])
        calls.append((kw["method"], payload))
        if kw["method"] == "createAcpSession":
            return json.dumps({"success": True, "session": "acp-9"})
        if kw["method"] == "sendToAcp":
            return json.dumps({"success": True, "turnId": "t1"})
        return "{}"

    room = make_room()
    room.local_participant.perform_rpc = AsyncMock(side_effect=perform_rpc)
    return room


@pytest.fixture
def skill_dir(monkeypatch, tmp_path):
    from eurus.tools import skills_tool

    monkeypatch.setattr(skills_tool, "SKILLS_DIR", tmp_path)
    d = tmp_path / "pdf-text"
    d.mkdir()
    (d / "SKILL.md").write_text("---\nname: pdf-text\ndescription: d\n---\n# B\n")
    return d


@pytest.mark.asyncio
async def test_skill_build_opens_session_in_skill_folder_without_worktree(skill_dir):
    runtime, _ = make_runtime()
    calls = []
    voice = AcpVoice(build_client(calls), runtime)
    voice.host = "voice_user"
    out = json.loads(await voice._skill_build("pdf-text", "convert a PDF to text"))
    assert out == {"success": True, "session": "acp-9", "turnId": "t1"}
    assert [m for m, _ in calls] == ["createAcpSession", "sendToAcp"]
    assert calls[0][1] == {"cwd": str(skill_dir), "profile": "claude", "isolate": False}
    message = calls[1][1]["message"]
    assert "convert a PDF to text" in message and "PEP 723" in message and "SKILL.md" in message
    assert calls[1][1]["session"] == "acp-9" and calls[1][1]["waitForResponse"] is False


@pytest.mark.asyncio
async def test_skill_build_sets_the_model_before_sending(skill_dir):
    runtime, _ = make_runtime()
    calls = []
    voice = AcpVoice(build_client(calls), runtime, builder={"profile": "claude", "model": "opus"})
    voice.host = "voice_user"
    await voice._skill_build("pdf-text", "x")
    assert [m for m, _ in calls] == ["createAcpSession", "setAcpOption", "sendToAcp"]
    assert calls[1][1] == {"configId": "model", "value": "opus", "session": "acp-9"}


@pytest.mark.asyncio
async def test_skill_build_errors_without_skill(skill_dir):
    runtime, _ = make_runtime()
    voice = AcpVoice(build_client([]), runtime)
    assert json.loads(await voice._skill_build("nope", "x"))["error"] == "not_found"


# ─── Flujos: turnos de una sesión con ejecución (add-agent-flows D4) ─────────


def flow_room():
    room = make_room()

    async def call(destination_identity, method, payload, response_timeout):
        if method == "listAcpSessions":
            return json.dumps({"sessions": [{"session": "acp-1", "cwd": "/r", "isActive": True}]})
        return json.dumps({"success": True})

    room.local_participant.perform_rpc = AsyncMock(side_effect=call)
    return room


async def flow_voice(*verdicts):
    from eurus.adapters import flow_file
    from eurus.adapters.livekit.flow_rpc import FlowEngine
    from eurus.config.paths import FLOWS_DIR

    pending = list(verdicts)

    async def complete(llm, ctx):
        return pending.pop(0)

    runtime, _ = make_runtime(agent_state="speaking")
    voice = AcpVoice(flow_room(), runtime, code_agents=NO_AUTO_REPLY)
    voice.host = "voice_user"
    engine = FlowEngine(voice=voice, emit=voice._emit, voice_llm=lambda: "judge", complete=complete)
    voice.flows = engine
    flow, _ = flow_file.parse((FLOWS_DIR / "goal/FLOW.md").read_text())
    run = await engine.launch(flow, {"objective": "o", "criteria": ["a", "b"]})
    return runtime, voice, run


def judged(kind, *met):
    return json.dumps(
        {
            "verdict": kind,
            "reason": f"r-{kind}",
            "criteria": [{"met": m} for m in met],
            "output": {"met": kind == "done"},
        }
    )


def sent_messages(voice):
    calls = voice.room.local_participant.perform_rpc.call_args_list
    return [
        json.loads(c.kwargs["payload"])["message"]
        for c in calls
        if c.kwargs["method"] == "sendToAcp"
    ]


async def flow_turn(voice, turn_id, response="x\nEstado: listo", **extra):
    reply = json.loads(
        await voice.acp_response(
            rpc({"session": "acp-1", "turnId": turn_id, "response": response, **extra})
        )
    )
    await asyncio.gather(*voice._signals)
    return reply


@pytest.mark.asyncio
async def test_flow_intermediate_turn_is_silent_and_continuation_carries_outbox():
    runtime, voice, run = await flow_voice(judged("continue", True, False))
    assert "La meta: o" in sent_messages(voice)[0]
    await queue(voice, "acp-1", "y revisa el README")
    assert await flow_turn(voice, "t1") == {"ok": True, "flow": True}
    assert voice.notices == {}
    assert "CODE_AGENT_TURN_DONE" in [c.args[0] for c in runtime.bus.emit.call_args_list]
    last = sent_messages(voice)[-1]
    assert "r-continue" in last and "y revisa el README" in last
    # goal is work → judge: the work turn and the judge's evaluation count one turn each
    assert "acp-1" not in waiting(voice) and run.turns == 2
    assert run.trail == ["work", "judge", "work"]


@pytest.mark.asyncio
async def test_flow_final_turn_queues_one_notice():
    _, voice, run = await flow_voice(judged("done", True, True))
    await flow_turn(voice, "t1")
    assert run.status == "done"
    (notice,) = [e for e in voice.queue.entries if e.source == "flow"]
    assert notice.subject == run.id and notice.origin == (run.id,)
    assert notice.kind == "flow_finished" and notice.text.startswith("terminado en")


@pytest.mark.asyncio
async def test_flow_cancelled_turn_pauses_without_judge():
    _, voice, run = await flow_voice()  # sin veredictos: llamar al juez fallaría
    reply = await flow_turn(voice, "t1", stopReason="cancelled")
    assert reply["cancelled"] and run.status == "paused"
    assert voice.notices == {} and run.turns == 0
    await flow_turn(voice, "t2")  # pausada: el turno se anuncia como siempre
    assert len(voice.notices) == 1


@pytest.mark.asyncio
async def test_flow_direct_text_and_bridge_pause_the_run():
    _, voice, run = await flow_voice()
    await voice.acp_response(rpc({"session": "acp-1", "direct": True, "message": "m"}))
    assert run.status == "paused" and "directamente" in run.reason
    _, voice, run = await flow_voice()
    await voice.bridge_enter("acp-1")
    assert run.status == "paused" and "puente" in run.reason


# --- widen-agent-autonomy: reserved, trusted, ordered, commands window -----------------------

TRUSTED = ["^(uv run )?(python -m )?pytest\\b"]


def command_permission(command, request_id="r1", kind="execute"):
    return {
        **PERMISSION,
        "requestId": request_id,
        "session": "acp-1",
        "toolCall": {"title": command, "kind": kind, "rawInput": {"cmd": command}},
    }


def reserved(voice, command):
    pending = Mock(
        session="acp-1", tool_call={"rawInput": {"cmd": command}}, cwd=None, user_only=False
    )
    return voice._reserved(pending, {"kind": "allow_once"})


def test_reserved_commands():
    voice = AcpVoice(make_room(), make_runtime()[0])
    for command in (
        "git push origin x",
        "rm -rf build",
        "git checkout main",
        "git switch -c x",
        "git branch -D old",
        "git reset --hard HEAD~1",
        "git clean -fd",
        "git stash drop",
        "git restore file.py",
    ):
        assert reserved(voice, command), command
    assert not reserved(voice, "git status") and not reserved(voice, "git branch -a")


def test_trusted_needs_every_chained_segment_and_a_non_empty_list():
    from eurus.adapters.livekit.acp_rpc import _trusted

    assert _trusted("pytest", TRUSTED) and _trusted("uv run python -m pytest tests/", TRUSTED)
    assert _trusted("pytest && pytest -x; pytest | cat", ["^pytest", "^cat"])
    assert not _trusted("pytest && git push", TRUSTED)
    assert not _trusted("pytest $(rm -rf ~)", TRUSTED)
    assert not _trusted("pytest", []) and not _trusted("", TRUSTED)


async def ask_cmd(voice, runtime, command, kind="execute"):
    registered(voice)
    task = asyncio.create_task(
        voice.request_permission(rpc(command_permission(command, kind=kind)))
    )
    await settle(voice)
    return task


def choose_tool(voice):
    return next(t for t in voice.tools if t.info.name == "permission_choose")


@pytest.mark.asyncio
async def test_choose_scenarios_of_the_autonomous_approval():
    cfg = {"auto_reply": True, "auto_reply_limit": 4, "trusted_commands": TRUSTED}
    for command, reason, approved in [
        ("uv run python -m pytest tests/", "trusted", True),  # comando de confianza
        ("pytest && git push", "trusted", False),  # tramo fuera de la lista
        ("git push origin feature", "ordered", True),  # la orden levanta lo reservado
        ("git reset --hard", "task", False),  # reservado por inferencia
        ("rm -rf build", "task", False),  # reservado sin orden
        ("rm -rf build", "trusted", False),
    ]:
        runtime, _ = make_runtime()
        voice = AcpVoice(client(), runtime, code_agents=cfg)
        task = await ask_cmd(voice, runtime, command)
        result = await choose_tool(voice)(option_id="allow", reason=reason, note="x")
        assert result.startswith("Decision") == approved, (command, reason)
        if approved:
            assert json.loads(await task) == {"decision": "answered", "optionId": "allow"}
            assert events(runtime, "CODE_AGENT_PERMISSION")[-1]["stage"] == "auto_approved"
        else:
            assert result.startswith("needs_user")
            task.cancel()


@pytest.mark.asyncio
async def test_ordered_never_lifts_allow_always_and_user_turn_blocks_autonomy():
    cfg = {"auto_reply": True, "auto_reply_limit": 4, "trusted_commands": TRUSTED}
    runtime, callbacks = make_runtime()
    voice = AcpVoice(client(), runtime, code_agents=cfg)
    permission = command_permission("git push")
    permission["options"] = [{"id": "always", "kind": "allow_always"}, *permission["options"]]
    registered(voice)
    task = asyncio.create_task(voice.request_permission(rpc(permission)))
    await settle(voice)
    assert (await choose_tool(voice)(option_id="always", reason="ordered")).startswith("needs_user")
    callbacks["user_input_transcribed"](SimpleNamespace(is_final=True))  # the user answers
    await asyncio.sleep(0)
    await choose_tool(voice)(option_id="allow", reason="trusted")
    assert json.loads(await task)["optionId"] == "allow"
    assert events(runtime, "CODE_AGENT_PERMISSION")[-1]["stage"] == "answered"
    assert voice.command_windows == {}  # decided by the user: no window


@pytest.mark.asyncio
async def test_commands_window_opens_then_updates_and_needs_content(tmp_path):
    cfg = {"auto_reply": True, "auto_reply_limit": 4, "trusted_commands": TRUSTED}
    runtime, _ = make_runtime()
    room = client()
    voice = AcpVoice(room, runtime, code_agents=cfg)
    voice.windows = True
    voice.labels["acp-1"] = "eurus-tauri · claude"
    calls = []
    window_file = tmp_path / ".eurus" / "tmp" / "comandos.md"
    window_file.parent.mkdir(parents=True)

    async def perform_rpc(**kw):
        calls.append((kw["method"], json.loads(kw["payload"])))
        if kw["method"] == "showContent":
            window_file.write_text(json.loads(kw["payload"])["content"])
            return json.dumps({"windowId": f"w{len(calls)}", "path": str(window_file)})
        return json.dumps({"success": True})

    room.local_participant.perform_rpc = AsyncMock(side_effect=perform_rpc)
    for i, command in enumerate(["pytest -x", "pytest tests/a"]):
        pending = Mock(session="acp-1", question=command, tool_call={"rawInput": {"cmd": command}})
        await voice._show_command(pending, f"prueba {i}")
    assert [m for m, _ in calls] == ["showContent", "updateContent"]
    assert calls[0][1]["title"] == "Comandos · eurus-tauri"
    # Later lines rewrite the window's file; update only checks the window is still open.
    assert calls[1][1] == {"windowId": "w1"}
    body = window_file.read_text().splitlines()
    assert body[0].endswith("pytest -x  — prueba 0") and body[1].endswith("— prueba 1")
    for _ in range(60):
        await voice._show_command(pending, "n")
    assert len(voice.command_lines["acp-1"]) == 50
    calls.clear()
    voice.windows = False  # the client has no `content` namespace
    await voice._show_command(pending, "n")
    assert calls == []


@pytest.mark.asyncio
async def test_auto_approval_opens_the_window_through_choose():
    cfg = {"auto_reply": True, "auto_reply_limit": 4, "trusted_commands": TRUSTED}
    runtime, _ = make_runtime()
    room = client()
    voice = AcpVoice(room, runtime, code_agents=cfg)
    voice.windows = True
    task = await ask_cmd(voice, runtime, "pytest")
    await choose_tool(voice)(option_id="allow", reason="trusted", note="corre las pruebas")
    await task
    shown = [
        json.loads(c.kwargs["payload"])
        for c in room.local_participant.perform_rpc.call_args_list
        if c.kwargs["method"] == "showContent"
    ]
    assert len(shown) == 1 and "pytest  — corre las pruebas" in shown[0]["content"]


@pytest.mark.asyncio
async def test_decision_in_the_notice_turn_counts_and_respects_the_limit():
    runtime, _ = make_runtime()
    runtime.session.generate_reply.return_value = held = FakeHandle()
    voice = AcpVoice(make_room(), runtime, code_agents={"auto_reply": True, "auto_reply_limit": 1})
    send, sent = wrapped_send(voice)
    await voice.acp_response(rpc(QUESTION))
    for _ in range(6):
        await asyncio.sleep(0)
    decision = "corrige las dos pruebas que fallan"
    assert json.loads(await send(raw_arguments={"session": "acp-1", "message": decision}))
    assert voice.auto_replies == {"acp-1": 1}
    capped = json.loads(await send(raw_arguments={"session": "acp-1", "message": "sigue"}))
    assert capped == {"success": False, "error": "auto_reply_limit"}
    held.released.set()
    await settle(voice)
    assert [a["message"] for a in sent] == [decision]


@pytest.mark.asyncio
async def test_commands_window_reopens_when_the_user_closed_it(tmp_path):
    tmp = tmp_path / ".eurus" / "tmp"
    tmp.mkdir(parents=True)
    runtime, _ = make_runtime()
    room = make_room()
    voice = AcpVoice(room, runtime)
    voice.windows = True
    calls = []

    async def perform_rpc(**kw):
        calls.append(kw["method"])
        if kw["method"] == "showContent":
            n = calls.count("showContent")
            (tmp / f"c{n}.md").write_text("")
            return json.dumps({"windowId": f"w{n}", "path": str(tmp / f"c{n}.md")})
        return json.dumps({"success": False, "error": "not_found"})

    room.local_participant.perform_rpc = AsyncMock(side_effect=perform_rpc)
    pending = Mock(session="acp-1", question="pytest", tool_call={"rawInput": {"cmd": "pytest"}})
    await voice._show_command(pending, "a")
    await voice._show_command(pending, "b")
    assert calls == ["showContent", "updateContent", "showContent"]
    assert voice.command_windows == {"acp-1": ("w2", os.path.realpath(tmp / "c2.md"))}


@pytest.mark.asyncio
async def test_commands_window_without_a_file_is_replaced_not_duplicated():
    runtime, _ = make_runtime()
    room = make_room()
    voice = AcpVoice(room, runtime)
    voice.windows = True
    calls = []

    async def perform_rpc(**kw):
        calls.append(kw["method"])
        n = calls.count("showContent")
        return json.dumps({"windowId": f"w{n}", "path": "~/.zshrc", "success": True})

    room.local_participant.perform_rpc = AsyncMock(side_effect=perform_rpc)
    pending = Mock(session="acp-1", question="pytest", tool_call={"rawInput": {"cmd": "pytest"}})
    await voice._show_command(pending, "a")
    await voice._show_command(pending, "b")
    assert calls == ["showContent", "closeWindow", "showContent"]
    assert voice.command_windows == {"acp-1": ("w2", "")}


def test_reserved_and_trusted_resist_shell_tricks():
    from eurus.adapters.livekit.acp_rpc import RESERVED_COMMAND, _temp_file, _trusted

    for cmd in (
        "git -C . reset --hard",
        "git --git-dir=.. reset --hard",
        "git -c x=y push",
        "git branch --delete --force x",
        "git stash clear",
    ):
        assert RESERVED_COMMAND.search(cmd), cmd
    for cmd in ("git status", "git branch -d x", "git reset HEAD~1"):
        assert not RESERVED_COMMAND.search(cmd), cmd
    pats = [r"^(uv run )?(python -m )?pytest\b", r"^tail\b"]
    assert _trusted("pytest 2>&1 | tail -5", pats)
    for cmd in ("pytest & curl x", "pytest > ~/.zshrc", "pytest <(curl x)"):
        assert not _trusted(cmd, pats), cmd
    assert _temp_file("~/.zshrc") == ""


# -- inbound queue: delivery text, corrections, checks, `acp_outbox` -----------------------------


def wrapped(voice, name="acp_send", result=None):
    from livekit.agents.llm import ToolContext

    seen = []
    schema = {"name": name, "description": "d", "parameters": {"type": "object"}}

    async def raw(raw_arguments: dict) -> str:
        seen.append(raw_arguments)
        return json.dumps(result or {"success": False, "error": "busy"})

    tools = ToolContext(voice.wrap_tools([function_tool(raw, raw_schema=schema)]))
    return tools.function_tools[name], seen


@pytest.mark.asyncio
async def test_delivery_text_one_message_as_is_several_under_the_header_and_free_session():
    runtime, _ = make_runtime()
    room = client()
    voice = AcpVoice(room, runtime)
    await queue(voice, "acp-1", "uno")
    await voice._flush("acp-1")
    assert sends(room)[-1]["message"] == "uno"  # one message: no header
    await queue(voice, "acp-1", "uno", "dos")
    await voice._flush("acp-1")
    assert sends(room)[-1]["message"] == f"{HEADER}\n1. uno\n2. dos"
    await queue(voice, "acp-1", "uno")
    assert await voice.send("acp-1", "continúa") == "sent"  # free session with a queue
    assert sends(room)[-1]["message"] == f"{HEADER}\n1. uno\n2. continúa"
    assert await voice.send("acp-1", "solo") == "sent"
    assert sends(room)[-1]["message"] == "solo"


@pytest.mark.asyncio
async def test_replaces_swaps_in_place_and_reports_already_sent_and_not_found():
    runtime, _ = make_runtime()
    busy = {"on": True}
    room = client(busy=busy)
    voice = AcpVoice(room, runtime)
    send, _seen = wrapped(voice)
    await queue(voice, "acp-1", "añade tests al login", "usa pytest")
    reply = json.loads(
        await send(
            raw_arguments={"message": "añade tests al login, sin integración", "replaces": "q1"}
        )
    )
    assert reply["replaced"] is True and reply["id"] == "q1" and reply["session"] == "acp-1"
    assert waiting(voice) == {"acp-1": ["añade tests al login, sin integración", "usa pytest"]}
    last = events(runtime, "CODE_AGENT_OUTBOX")[-1]
    assert (last["stage"], last["id"], last["text"]) == (
        "replaced",
        "q1",
        "añade tests al login, sin integración",
    )
    busy["on"] = False
    await voice._flush("acp-1")
    again = json.loads(await send(raw_arguments={"message": "x", "replaces": "q1"}))
    assert again == {"success": False, "error": "already_sent", "turnId": "t"}
    missing = json.loads(await send(raw_arguments={"message": "x", "replaces": "q9"}))
    assert missing == {"success": False, "error": "not_found"}
    assert len(sends(room)) == 1  # nothing else went out


def correcting(cancel=None, busy=True):
    """A session mid-turn whose client answers `cancel` to cancelAcp (default: it works)."""
    runtime, _ = make_runtime()
    state = {"on": busy}
    room = client(sessions=[{"session": "acp-1", "isActive": True, "busy": busy}], busy=state)
    answer = room.local_participant.perform_rpc.side_effect

    async def perform_rpc(**kw):
        if kw["method"] == "cancelAcp":
            return json.dumps(cancel or {"success": True})
        return await answer(**kw)

    room.local_participant.perform_rpc.side_effect = perform_rpc
    return runtime, room, AcpVoice(room, runtime), state


def cancels(room):
    calls = room.local_participant.perform_rpc.call_args_list
    return [c for c in calls if c.kwargs["method"] == "cancelAcp"]


async def end_turn(voice, state, turn="t1", stop="cancelled", **extra):
    state["on"] = False
    end = {"session": "acp-1", "turnId": turn, "response": "a", "stopReason": stop, **extra}
    await voice.acp_response(rpc(end))


CORRECTION = {"message": "mejor pytest", "interrupt": True}


@pytest.mark.asyncio
@pytest.mark.parametrize("replaces", [False, True])
@pytest.mark.parametrize("direct", [{}, {"direct": True}])  # also over a turn typed in the panel
async def test_send_interrupt_cancels_and_delivers_the_whole_queue_once(replaces, direct):
    _, room, voice, state = correcting()
    send, seen = wrapped(voice)
    await queue(voice, "acp-1", "uno", "dos")
    voice._user_turns += 1
    args = {**CORRECTION, "replaces": "q1"} if replaces else CORRECTION
    reply = json.loads(await send(raw_arguments=args))
    assert reply["interrupting"] is True and reply["queued"] is True and "turnId" not in reply
    assert all("interrupt" not in a for a in seen)  # the host never sees it
    assert len(cancels(room)) == 1 and sends(room) == []
    await end_turn(voice, state, **direct)
    texts = ["mejor pytest", "dos"] if replaces else ["uno", "dos", "mejor pytest"]
    lines = "\n".join(f"{i}. {t}" for i, t in enumerate(texts, 1))
    assert [s["message"] for s in sends(room)] == [f"{HEADER}\n{lines}"]
    await queue(voice, "acp-1", "tres")
    await end_turn(voice, state, "t2")  # a later stop keeps the queue
    assert len(sends(room)) == 1 and waiting(voice) == {"acp-1": ["tres"]}


@pytest.mark.asyncio
async def test_send_interrupt_when_the_turn_ends_first_goes_out_once():
    _, room, voice, state = correcting()
    send, _seen = wrapped(voice)
    await send(raw_arguments=CORRECTION)
    await end_turn(voice, state, stop="end_turn")  # it ended by itself, not cancelled
    assert [s["message"] for s in sends(room)] == ["mejor pytest"]
    await queue(voice, "acp-1", "otra")
    await end_turn(voice, state, "t2")
    assert len(sends(room)) == 1 and waiting(voice) == {"acp-1": ["otra"]}


@pytest.mark.asyncio
async def test_send_interrupt_never_cancels_the_turn_that_carries_the_message():
    """The turn ends while the message is being queued: that end already delivers it."""
    _, room, voice, state = correcting()
    send, _seen = wrapped(voice)
    add, ending, gate = voice.outbox.add, [], asyncio.Event()
    answer = room.local_participant.perform_rpc.side_effect

    async def slow_send(**kw):
        if kw["method"] == "sendToAcp":
            await gate.wait()
        return await answer(**kw)

    async def add_as_it_ends(*args, **kw):
        id = await add(*args, **kw)
        ending.append(asyncio.create_task(end_turn(voice, state, stop="end_turn")))
        while not sends(room):
            await asyncio.sleep(0)
        asyncio.get_running_loop().call_soon(gate.set)
        return id

    room.local_participant.perform_rpc.side_effect = slow_send
    voice.outbox.add = add_as_it_ends
    reply = json.loads(await send(raw_arguments=CORRECTION))
    await ending[0]
    assert reply == {"success": True, "session": "acp-1", "turnId": "t"}
    assert cancels(room) == [] and len(sends(room)) == 1


@pytest.mark.asyncio
async def test_send_interrupt_then_stop_keeps_the_queue():
    _, room, voice, state = correcting()
    send, _seen = wrapped(voice)
    stop, _stops = wrapped(voice, "acp_cancel", {"success": True})
    await send(raw_arguments=CORRECTION)
    assert json.loads(await stop(raw_arguments={})) == {"success": True, "queued": 1}
    await end_turn(voice, state)
    assert sends(room) == [] and waiting(voice) == {"acp-1": ["mejor pytest"]}


@pytest.mark.asyncio
async def test_send_interrupt_with_a_failed_cancel_keeps_the_message_and_says_so():
    _, room, voice, state = correcting(cancel={"success": False, "error": "Session not found"})
    send, _seen = wrapped(voice)
    reply = json.loads(await send(raw_arguments=CORRECTION))
    assert reply["success"] is False and reply["error"] == "cancel_failed"
    assert reply["queued"] is True and "interrupting" not in reply
    await end_turn(voice, state)  # no mark left behind
    assert sends(room) == [] and waiting(voice) == {"acp-1": ["mejor pytest"]}


@pytest.mark.asyncio
async def test_send_interrupt_to_a_free_session_goes_directly():
    _, room, voice, _state = correcting(busy=False)
    send, seen = wrapped(voice, result={"success": True, "session": "acp-1", "turnId": "t"})
    assert json.loads(await send(raw_arguments=CORRECTION))["turnId"] == "t"
    assert seen == [{"message": "mejor pytest"}]
    await queue(voice, "acp-1", "uno", "dos")  # what a stop left waiting
    reply = json.loads(await send(raw_arguments={**CORRECTION, "replaces": "q1"}))
    assert reply == {"success": True, "session": "acp-1", "turnId": "t"}
    assert [s["message"] for s in sends(room)] == [f"{HEADER}\n1. mejor pytest\n2. dos"]
    assert cancels(room) == []


@pytest.mark.asyncio
async def test_send_interrupt_is_refused_inline_and_in_autonomous_replies():
    _, room, voice, _state = correcting()
    send, seen = wrapped(voice)
    refused = {"success": False, "error": "interrupt_not_allowed"}
    inline = await send(raw_arguments={**CORRECTION, "waitForResponse": True})
    voice._answerable = {"acp-1": "t"}
    autonomous = await send(raw_arguments={**CORRECTION, "session": "acp-1"})
    assert json.loads(inline) == json.loads(autonomous) == refused
    assert seen == [] and cancels(room) == [] and waiting(voice) == {}


@pytest.mark.asyncio
async def test_session_cancel_reports_queued_and_keeps_the_queue():
    _, room, voice, state = correcting()
    stop, _seen = wrapped(voice, "acp_session", {"success": True})
    await queue(voice, "acp-1", "uno", "dos")
    reply = json.loads(await stop(raw_arguments={"action": "cancel"}))
    assert reply == {"success": True, "queued": 2}
    await end_turn(voice, state)
    assert sends(room) == [] and waiting(voice) == {"acp-1": ["uno", "dos"]}


@pytest.mark.asyncio
async def test_check_drops_a_paused_flow_message_silently_and_tells_about_the_users():
    runtime, _ = make_runtime(agent_state="speaking")
    voice = AcpVoice(client(), runtime)
    voice.flows = SimpleNamespace(is_active=lambda run: run != "paused")
    await voice.outbox.add("acp-1", "de flujo", run="paused")
    await voice.outbox.add("acp-1", "del usuario")
    assert await voice.outbox.due("acp-1") != []
    assert waiting(voice) == {"acp-1": ["del usuario"]}
    voice.outbox.open = set()  # the session closed
    assert await voice.outbox.due("acp-1") == []
    reasons = [e.get("reason") for e in events(runtime, "CODE_AGENT_OUTBOX") if "reason" in e]
    assert reasons == ["check", "check"]
    [notice] = [e for e in voice.queue.entries if e.kind == "outbox_dropped"]
    assert notice.text == "del usuario" and notice.subject == "acp-1"  # only the user's


@pytest.mark.asyncio
async def test_acp_outbox_tool_lists_removes_edits_and_reports_errors():
    runtime, _ = make_runtime()
    busy = {"on": True}
    voice = AcpVoice(client(busy=busy), runtime)
    call = lambda **kw: voice._outbox_tool(kw)  # noqa: E731
    assert json.loads(await call(action="remove")) == {"success": False, "error": "not_found"}
    await queue(voice, "acp-1", "borra la rama vieja", "usa pytest")
    listing = json.loads(await call(action="list"))
    queued = listing["sessions"][0]["queued"]
    assert [(q["id"], q["text"], q["flow"]) for q in queued] == [
        ("q1", "borra la rama vieja", False),
        ("q2", "usa pytest", False),
    ]
    edited = json.loads(await call(action="edit", text="usa unittest"))  # last, no id
    assert edited == {"success": True, "session": "acp-1", "id": "q2"}
    removed = json.loads(await call(action="remove", id="q1", session="acp-1"))
    assert removed["id"] == "q1" and waiting(voice) == {"acp-1": ["usa unittest"]}
    assert events(runtime, "CODE_AGENT_OUTBOX")[-1]["reason"] == "user"
    busy["on"] = False
    await voice._flush("acp-1")
    gone = json.loads(await call(action="remove", id="q2"))
    assert gone == {"success": False, "error": "already_sent", "turnId": "t"}
    assert json.loads(await call(action="remove", id="q7"))["error"] == "not_found"
    assert json.loads(await call(action="edit", id="q7"))["error"] == "text_required"
    assert json.loads(await call(action="remove", session="nope"))["error"] == "no_session"


@pytest.mark.asyncio
async def test_acp_outbox_list_without_open_sessions_is_no_session():
    runtime, _ = make_runtime()
    voice = AcpVoice(client(sessions=[]), runtime)
    assert json.loads(await voice._outbox_tool({"action": "list"})) == {
        "success": False,
        "error": "no_session",
    }


@pytest.mark.asyncio
async def test_list_sessions_reports_queued_per_session():
    runtime, _ = make_runtime()
    voice = AcpVoice(client(), runtime)
    await queue(voice, "acp-1", "uno", "dos")
    listing = json.dumps({"sessions": [{"session": "acp-1"}, {"session": "acp-2"}]})
    tool = function_tool(
        AsyncMock(return_value=listing),
        raw_schema={"name": "acp_list_sessions", "description": "d", "parameters": {}},
    )
    [wrapped_tool] = voice.wrap_tools([tool])
    result = json.loads(await wrapped_tool(raw_arguments={}))
    assert [s["queued"] for s in result["sessions"]] == [2, 0]


@pytest.mark.asyncio
async def test_acp_outbox_tool_is_published_with_the_code_tools():
    runtime, _ = make_runtime()
    runtime.agent.base_tools = []
    voice = acp_rpc.register(SimpleNamespace(register_rpc_method=Mock()), make_room(), runtime)
    assert [t.id for t in runtime.agent.base_tools] == ["acp_outbox"] == [voice.outbox_tool.id]
    from eurus.agent.contexts import CODE_TOOLS

    assert "acp_outbox" in CODE_TOOLS


# -- avisos: origin, merge, hold, expiry, check, focus -------------------------------------------


def waiting_notices(voice):
    return [e for e in voice.queue.entries if isinstance(e, acp_rpc.Notice)]


def configured_defaults():
    import yaml

    from eurus.config.paths import CONFIG_PATH
    from eurus.config.settings import settings_from_dict

    return settings_from_dict(yaml.safe_load(CONFIG_PATH.read_text()))


@pytest.mark.asyncio
async def test_turns_of_one_message_chain_share_origin_and_subagents_by_call():
    runtime, _ = make_runtime(agent_state="speaking")
    voice = AcpVoice(client(busy={"on": True}), runtime)
    voice._rooted("acp-1", "t1", [])  # the turn in flight starts its own chain
    assert await voice.send("acp-1", "y documenta") == "queued"  # waits behind turn t1
    [queued] = voice.outbox.pending("acp-1")
    assert queued.data["root"] == "t1"
    voice._rooted("acp-1", "t2", [queued])  # the follow-up turn it starts
    await voice.acp_response(reply("acp-1", "t1", "uno"))
    await voice.acp_response(reply("acp-1", "t2", "dos"))
    [notice] = waiting_notices(voice)
    assert notice.origin == ("acp-1", "t1") and notice.subject == "acp-1"
    assert notice.text == "uno\ndos"  # one topic, both contents in order


@pytest.mark.asyncio
async def test_subagent_start_and_end_share_origin_and_turns_do_not_merge_with_them():
    runtime, _ = make_runtime(agent_state="speaking")
    voice = AcpVoice(make_room(), runtime)
    call = {"toolCallId": "tc1", "title": "buscador", "session": "acp-1"}
    await voice.acp_tool_call(rpc({**call, "kind": "subagent_started"}))
    await voice.acp_response(reply("acp-1", "t1", "listo"))
    started, task = waiting_notices(voice)
    assert started.subject == task.subject == "acp-1" and started.origin != task.origin
    await voice.acp_tool_call(rpc({**call, "kind": "subagent_completed", "report": "hallé 3"}))
    kinds = [n.kind for n in waiting_notices(voice)]
    assert sorted(kinds) == ["subagent_completed", "task"]  # the start went obsolete
    assert {n.origin for n in waiting_notices(voice)} == {("acp-1", "tc1"), ("acp-1", "t1")}
    # the same toolCallId repeated by the client is a duplicate, not a new announcement
    await voice.acp_tool_call(rpc({**call, "kind": "subagent_completed", "report": "hallé 3"}))
    assert len(waiting_notices(voice)) == 2


@pytest.mark.asyncio
async def test_a_burst_of_two_turns_a_second_apart_is_said_once_with_the_default_hold():
    runtime, _ = make_runtime(agent_state="speaking")
    voice = AcpVoice(make_room(), runtime)
    voice.queue.mailbox.defaults = configured_defaults().mailbox["sources"]
    voice._roots[("acp-1", "t2")] = "t1"  # the second turn belongs to the same order
    await voice.acp_response(reply("acp-1", "t1", "encontré el fallo"))
    [first] = waiting_notices(voice)
    first.received_at -= 1.0  # the second arrives a second later
    await voice.acp_response(reply("acp-1", "t2", "corregido"))
    [merged] = waiting_notices(voice)
    assert merged.text == "encontré el fallo\ncorregido" and merged.merges == 1
    assert voice.queue.waiting() == []  # still inside the 2 s hold, counted from the first
    merged.received_at -= 1.2
    assert voice.queue.waiting() == [merged]
    runtime.session.agent_state = "listening"
    voice._on_state(SimpleNamespace(new_state="listening"))
    await settle(voice)
    runtime.session.generate_reply.assert_called_once()


@pytest.mark.asyncio
async def test_a_subagent_start_not_said_in_20_s_expires_and_one_already_finished_is_checked():
    runtime, _ = make_runtime(agent_state="speaking")
    voice = AcpVoice(make_room(), runtime)
    voice.queue.mailbox.defaults = configured_defaults().mailbox["sources"]
    call = {
        "toolCallId": "tc1",
        "title": "buscador",
        "session": "acp-1",
        "kind": "subagent_started",
    }
    await voice.acp_tool_call(rpc(call))
    [started] = waiting_notices(voice)
    assert (started.hold, started.expires) == (3.0, 20.0)
    started.received_at -= 21
    await voice.queue.mailbox.sweep()
    assert waiting_notices(voice) == []
    assert ("subagent_started", "dropped", "expired") in [
        (e["kind"], e["stage"], e.get("reason")) for e in events(runtime, "NOTICE")
    ]
    # an end that already arrived (and was said alone) makes a late start worthless: `check`
    await voice.acp_tool_call(rpc({**call, "toolCallId": "tc2"}))
    voice.finished_subagents.add("tc2")
    [late] = waiting_notices(voice)
    assert await voice.queue.mailbox.verify(late) is None
    assert events(runtime, "NOTICE")[-1]["reason"] == "check"


@pytest.mark.asyncio
async def test_acp_contradictions_by_rule_and_a_cancelled_turn_corrects_what_waits():
    runtime, _ = make_runtime(agent_state="speaking")
    voice = AcpVoice(make_room(), runtime)
    Notice = acp_rpc.Notice
    start = Notice("s", "a", "x", "subagent_started", origin=("s", "c"))
    end = Notice("s", "b", "y", "subagent_completed", origin=("s", "c"))
    task = Notice("s", "t", "z")
    cancelled = Notice("s", "t", "", "task_cancelled", origin=task.origin)
    assert voice.contradicts(start, end) and voice.contradicts(task, cancelled)
    assert not voice.contradicts(task, Notice("s", "t2", "w"))  # a second turn only continues
    assert not voice.contradicts(end, start)
    assert voice.merge(task, cancelled).obsolete and voice.merge(start, end).obsolete
    assert not voice.merge(task, Notice("s", "t2", "w")).obsolete
    # a cancelled turn whose chain has a notice waiting leaves a correction behind
    voice._roots[("s", "t2")] = "t"  # the cancelled follow-up belongs to the same order
    await voice.acp_response(reply("s", "t", "resumen"))
    await voice.acp_response(rpc({"session": "s", "turnId": "t2", "stopReason": "cancelled"}))
    assert [n.kind for n in waiting_notices(voice)] == ["task_cancelled"]
    assert voice.body(waiting_notices(voice)[0]) == "the turn was cancelled"


@pytest.mark.asyncio
async def test_the_task_notice_of_a_closed_session_is_checked_and_dropped():
    runtime, _ = make_runtime(agent_state="speaking")
    voice = AcpVoice(make_room(), runtime)
    voice._open_ids = {"acp-1"}
    await voice.acp_response(reply("acp-2", "t", "x"))
    [gone] = waiting_notices(voice)
    assert isinstance(await voice.check(gone), acp_rpc.Drop)
    voice._open_ids = {"acp-2"}
    assert isinstance(await voice.check(gone), acp_rpc.Keep)


@pytest.mark.asyncio
async def test_a_notice_arriving_during_a_confirmation_does_not_touch_it_and_waits_apart():
    runtime, _ = make_runtime()
    voice = AcpVoice(make_room(), runtime)
    voice.queue.playing = []  # Eurus confirms a send: the queue plays nothing
    await voice.acp_response(reply("acp-1", "t1", "respuesta"))
    assert voice.queue.handle is None and waiting_notices(voice)[0].continues is False


@pytest.mark.asyncio
async def test_focus_touches_and_the_three_formats_in_the_history_line():
    runtime, _ = make_runtime(agent_state="speaking")
    panels = [
        {"session": "acp-1", "cwd": "/w/eurus-agent", "profileName": "claude", "isActive": True},
        {"session": "acp-2", "cwd": "/w/web", "profileName": "Hermes"},
    ]
    voice = AcpVoice(client(sessions=panels), runtime)
    await voice._listing()
    await voice.send("acp-1", "arregla el login")  # not through the tool: no touch
    voice._last_send["acp-1"] = (0.0, "arregla el login")
    notice = acp_rpc.Notice("acp-1", "t", "corregido")
    # two sessions open, none touched: first time, topic and name
    assert voice.queue.line(notice) == (
        "[notification] sobre «arregla el login» (eurus-agent · claude): corregido"
    )
    voice.queue.presented.add("acp-1")
    assert voice.queue.line(notice) == "[notification] sobre «arregla el login»: corregido"
    send, _seen = wrapped(voice, result={"success": True, "session": "acp-1", "turnId": "t9"})
    await send(raw_arguments={"message": "sigue", "session": "acp-1"})  # the tool touches
    assert voice.queue.line(notice) == "[notification] corregido"
    voice.queue.focus_window = 0  # the rule is off: back to the topic
    assert voice.queue.line(notice).startswith("[notification] sobre «sigue»")  # last order
    voice.queue.focus_window = 120
    await voice.queue.clear()  # resetContext
    assert voice.queue.focus is None and voice.queue.presented == set()
    assert "(eurus-agent · claude)" in voice.queue.line(notice)
    runtime.state.bridge = "acp-2"  # bridged: in focus with no touch
    other = acp_rpc.Notice("acp-2", "t", "hola")
    assert voice.queue.line(other) == "[notification] hola"
    assert voice.queue.touch  # `acp_outbox` and `bridge` touch too (below)
    voice.queue.focus = None
    await voice._outbox_tool({"action": "list", "session": "acp-1"})
    assert voice.queue.focus is None  # `list` only reads
    await voice._outbox_tool({"action": "remove", "session": "acp-1"})
    assert voice.queue.focus[0] == "acp-1"


@pytest.mark.asyncio
async def test_a_single_open_session_is_in_focus_and_the_history_keeps_one_line_each():
    runtime, _ = make_runtime(agent_state="speaking")
    voice = AcpVoice(client(sessions=[{"session": "acp-1", "cwd": "/w/pagos"}]), runtime)
    await voice._listing()
    await voice.acp_response(reply("acp-1", "t1", "ok"))
    runtime.session.agent_state = "listening"
    voice._on_state(SimpleNamespace(new_state="listening"))
    await settle(voice)
    stored = runtime.agent.update_chat_ctx.call_args.args[0].items[-1].text_content
    assert stored == "[notification] ok"


@pytest.mark.asyncio
async def test_session_tool_cancels_like_acp_cancel_and_lists_with_queued():
    from livekit.agents.llm import ToolContext

    runtime, _ = make_runtime()
    panels = [{"session": "acp-1", "isActive": True, "busy": True}, {"session": "acp-2"}]
    voice = AcpVoice(client(sessions=panels), runtime)
    seen = []
    schema = {"name": "acp_session", "description": "d", "parameters": {"type": "object"}}

    async def raw_session(raw_arguments: dict) -> str:
        seen.append(raw_arguments)
        if raw_arguments.get("action") == "list":
            return json.dumps({"sessions": [{"session": "acp-1"}]})
        return json.dumps({"success": True})

    tools = ToolContext(voice.wrap_tools([function_tool(raw_session, raw_schema=schema)]))
    act = tools.function_tools["acp_session"]
    assert json.loads(await act(raw_arguments={"action": "cancel"})) == {
        "success": True,
        "queued": 0,
    }
    idle = json.loads(await act(raw_arguments={"action": "cancel", "session": "acp-2"}))
    assert idle == {"success": False, "error": "idle"}
    listing = json.loads(await act(raw_arguments={"action": "list"}))
    assert listing["sessions"][0]["queued"] == 0
    await act(raw_arguments={"action": "end", "session": "acp-2"})
    assert seen == [
        {"action": "cancel", "session": "acp-1"},
        {"action": "list"},
        {"action": "end", "session": "acp-2"},
    ]


def _send_probe(monkeypatch, used: bool, **target):
    runtime, _ = make_runtime()
    voice = AcpVoice(make_room(), runtime)
    found = {"session": "a", "used": used, **target}
    monkeypatch.setattr(voice, "_resolve", AsyncMock(return_value=found))
    return wrapped_send(voice)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "used, extra, refused",
    [(True, {}, True), (False, {}, False), (True, {"user_named": True}, False)],
)
async def test_a_code_order_does_not_go_into_a_used_session(monkeypatch, used, extra, refused):
    send, sent = _send_probe(monkeypatch, used)
    args = {"message": "arregla", "session": "a", "purpose": "code", **extra}
    out = json.loads(await send(raw_arguments=args))
    assert (out.get("error") == "needs_new_session") is refused
    assert bool(sent) is not refused
    assert not sent or set(sent[0]) == {"message", "session"}


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["code", "task"])
async def test_a_code_order_goes_on_in_the_session_that_writes_its_task(monkeypatch, kind):
    send, sent = _send_probe(monkeypatch, True, kind=kind, task="demo/a")
    args = {"message": "arregla", "session": "a", "purpose": "code"}
    await send(raw_arguments=args)
    assert bool(sent) is (kind == "code")  # an analysis goes to its code with `code_start`


@pytest.mark.asyncio
async def test_session_list_complete_with_total_and_without_empty_fields():
    from livekit.agents.llm import ToolContext

    runtime, _ = make_runtime()
    voice = AcpVoice(client(), runtime)
    panels = [
        {"session": f"acp-{n}", "title": "título " * 60, "plan": None, "hidden": False,
         "busy": n == 0, "worktree": {}}
        for n in range(40)
    ]  # fmt: skip
    schema = {"name": "acp_session", "description": "d", "parameters": {"type": "object"}}

    async def raw_session(raw_arguments: dict) -> str:
        return json.dumps({"success": True, "sessions": panels})

    tools = ToolContext(voice.wrap_tools([function_tool(raw_session, raw_schema=schema)]))
    out = await tools.function_tools["acp_session"](raw_arguments={"action": "list"})
    listing = json.loads(out)
    assert listing["total"] == 40
    assert listing["sessions"][0] == {
        "session": "acp-0", "title": "título " * 60, "busy": True, "queued": 0
    }  # fmt: skip
    assert [s["session"] for s in listing["sessions"]] == [p["session"] for p in panels]
    assert all(s["title"] == "título " * 60 and "plan" not in s for s in listing["sessions"])


@pytest.mark.asyncio
async def test_a_send_to_a_session_paused_on_its_question_goes_in_as_the_answer():
    from livekit.agents.llm import ToolContext

    runtime, _ = make_runtime()
    core = SimpleNamespace(
        call=AsyncMock(return_value={"ok": True, "session": "acp-2", "turnId": "t9"}),
        listeners=[], on_connect=[], voice=False,
    )  # fmt: skip
    voice = AcpVoice(client(), runtime, core=core)
    asked = SimpleNamespace(session="acp-2", request_id="q-1")
    voice.questions.open = SimpleNamespace(waiting=lambda: [asked])
    schema = {"name": "acp_send", "description": "d", "parameters": {"type": "object"}}

    async def raw_send(raw_arguments: dict) -> str:
        return json.dumps({"success": False, "error": "waiting_answer"})

    tools = voice.wrap_tools([function_tool(raw_send, raw_schema=schema)])
    send = ToolContext(tools).function_tools["acp_send"]
    reply = json.loads(await send(raw_arguments={"message": "usa pytest", "session": "acp-2"}))
    assert reply == {"success": True, "session": "acp-2", "answered": True, "turnId": "t9"}
    core.call.assert_awaited_with("respond", request="q-1", by="user", text="usa pytest")
    assert not voice.outbox  # never queued behind the question
