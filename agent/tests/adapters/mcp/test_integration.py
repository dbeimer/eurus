import asyncio
import json
import logging
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from eurus.adapters.livekit.session import SessionRuntime
from eurus.adapters.mcp.manager import MCPManager
from eurus.application.events import EventBus, EventContext
from eurus.application.state import ConversationState
from eurus.bootstrap.local import open_runtime
from eurus.config.settings import settings_from_dict


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [None, "agent", "runtime", "model"])
async def test_shared_composition_cleans_mcp_and_session_on_construction_errors(
    local_server, monkeypatch, failure
):
    config, pid_file, _ = local_server
    session = Mock(aclose=AsyncMock())
    monkeypatch.setattr(
        "eurus.adapters.livekit.factory.create_session", AsyncMock(return_value=session)
    )
    if failure == "agent":
        monkeypatch.setattr(
            "eurus.agent.agent.EurusVoiceAgent", Mock(side_effect=RuntimeError("agent failed"))
        )
    elif failure == "runtime":
        monkeypatch.setattr(
            "eurus.adapters.livekit.session.SessionRuntime",
            Mock(side_effect=RuntimeError("runtime failed")),
        )
    elif failure == "model":
        monkeypatch.setattr(
            "eurus.adapters.livekit.factory.create_session",
            AsyncMock(side_effect=RuntimeError("model failed")),
        )
    settings = replace(settings_from_dict({}), mcp_servers=(config,))
    if failure:
        with pytest.raises(RuntimeError, match=failure):
            async with open_runtime(settings):
                pytest.fail("must fail during creation")
    else:
        async with open_runtime(settings) as runtime:
            assert {tool.id for tool in runtime.agent.tools} >= {
                "get_time",
                "terminal",
                "mcp_local_echo",
            }
            manager = runtime.mcp
        assert not manager.clients and not manager._pending
    if failure != "model":
        session.aclose.assert_awaited_once()
    if config.transport == "stdio":
        import os

        with pytest.raises(ProcessLookupError):
            os.kill(int(pid_file.read_text()), 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("configs", [(), ("missing",)])
async def test_optional_or_unreachable_mcp_preserves_integrated_tools(monkeypatch, configs):
    from eurus.config.mcp import ServerConfig

    configs = tuple(ServerConfig(id, "stdio", command="/missing/eurus") for id in configs)
    session = Mock(aclose=AsyncMock())
    monkeypatch.setattr(
        "eurus.adapters.livekit.factory.create_session", AsyncMock(return_value=session)
    )
    async with open_runtime(replace(settings_from_dict({}), mcp_servers=configs)) as runtime:
        assert {"get_time", "terminal", "memory"} <= {tool.id for tool in runtime.agent.tools}
        assert not any(tool.id.startswith("mcp_") for tool in runtime.agent.tools)
    session.aclose.assert_awaited_once()


@pytest.mark.asyncio
async def test_events_capture_identity_and_hide_payloads_across_sessions(local_server, caplog):
    config, _, calls = local_server
    caplog.set_level(logging.DEBUG)
    buses = [EventBus("one"), EventBus("two")]
    subscriptions = [bus.subscribe() for bus in buses]
    state = {"conversation": 0}
    manager = await MCPManager(
        [config], event_context=lambda: EventContext(buses[0], state["conversation"])
    ).start()
    try:
        pending = asyncio.create_task(
            manager.call("local", "echo", {"text": "sentinel-secret", "delay": 0.1})
        )
        async with asyncio.timeout(2):
            while not calls.exists():
                await asyncio.sleep(0.01)
        state["conversation"] = 1
        result = await pending
        assert result["structuredContent"] == {"echo": "sentinel-secret"}
        events = []
        while not subscriptions[0].queue.empty():
            events.append(await subscriptions[0].get())
        call_events = [e for e in events if e.payload["stage"] == "call"]
        assert [e.payload["code"] for e in call_events] == ["started", "success"]
        assert all(e.session_id == "one" and e.conversation_id == 0 for e in call_events)
        assert subscriptions[1].queue.empty()
        assert "sentinel-secret" not in json.dumps([e.to_dict() for e in events])
        assert "sentinel-secret" not in str([r.__dict__ for r in caplog.records])
        new_state = ConversationState(session_id="one", conversation_id=1)
        for event in events:
            await new_state.on_event(event)
        assert not new_state.activity
    finally:
        await manager.aclose()
        for bus in buses:
            await bus.aclose()


def test_sdk_tool_debug_logs_redact_arguments(caplog):
    from eurus.adapters.mcp.manager import _isolate_sdk_logging

    _isolate_sdk_logging()
    caplog.set_level(logging.DEBUG)
    logging.getLogger("livekit.agents").debug(
        "executing tool",
        extra={
            "function": "mcp_local_echo",
            "lk.pii.arguments": "sentinel-secret",
        },
    )
    assert "sentinel-secret" not in str([r.__dict__ for r in caplog.records])


@pytest.mark.asyncio
async def test_tool_result_logging_and_view_do_not_contain_mcp_content(caplog):
    from loguru import logger

    session = Mock(aclose=AsyncMock())
    runtime = SessionRuntime(session)
    runtime._bind_events()
    callback = dict(runtime._callbacks)["function_tools_executed"]
    output = []
    sink = logger.add(lambda message: output.append(str(message)))
    try:
        callback(
            SimpleNamespace(
                function_calls=[SimpleNamespace(name="mcp_local_echo")],
                function_call_outputs=[SimpleNamespace(output="sentinel-secret", is_error=False)],
            )
        )
        assert "sentinel-secret" not in "".join(output)
        assert "sentinel-secret" not in str(runtime.state.activity)
        assert runtime.state.activity[-1].payload["result"] == {"status": "completed"}
    finally:
        logger.remove(sink)
        await runtime.aclose()


@pytest.mark.asyncio
async def test_reset_cancels_mcp_before_drain_and_reuses_the_same_client(local_server, monkeypatch):
    from livekit.agents import AgentSession, llm
    from livekit.agents.utils import http_context
    from livekit.plugins import openai

    from eurus.agent.agent import EurusVoiceAgent

    config, _, calls = local_server
    # A longer call timeout makes reset, rather than timeout, responsible for cancellation.
    config = replace(config, call_timeout_seconds=30)
    contexts = []
    attempts = 0

    class SimulatedAgent(EurusVoiceAgent):
        async def llm_node(self, chat_ctx, tools, model_settings):
            nonlocal attempts
            contexts.append(chat_ctx.copy())
            outputs = [item for item in chat_ctx.items if item.type == "function_call_output"]
            if outputs:
                assert "new-result" in outputs[-1].output
                yield "confirmed new-result"
            else:
                attempts += 1
                arguments = (
                    {"text": "old-result", "delay": 30} if attempts == 1 else {"text": "new-result"}
                )
                yield llm.ChatChunk(
                    id=f"reply{attempts}",
                    delta=llm.ChoiceDelta(
                        tool_calls=[
                            llm.FunctionToolCall(
                                name="mcp_local_echo",
                                call_id=f"call{attempts}",
                                arguments=json.dumps(arguments),
                            )
                        ]
                    ),
                )

    monkeypatch.setattr("eurus.agent.agent.EurusVoiceAgent", SimulatedAgent)
    tts = openai.TTS(api_key="unused")
    monkeypatch.setattr(tts, "stream", Mock(side_effect=AssertionError("unexpected TTS")))
    model = openai.LLM(api_key="unused")
    session = AgentSession(llm=model, tts=tts)
    monkeypatch.setattr(
        "eurus.adapters.livekit.factory.create_session", AsyncMock(return_value=session)
    )
    state = ConversationState(interaction_mode="text", state="listening")
    settings = replace(settings_from_dict({}), mcp_servers=(config,))
    async with http_context.open():
        async with open_runtime(settings, state=state) as runtime:
            await runtime.start(runtime.agent)
            client = runtime.mcp.clients["local"]
            assert runtime.interaction.submit("old secret")
            async with asyncio.timeout(3):
                while not calls.exists():
                    await asyncio.sleep(0.01)
            assert runtime.interaction.launch("reset")
            assert (await asyncio.wait_for(runtime.interaction.task, 3)).accepted
            assert state.conversation_id == 1 and not state.messages and not state.activity
            assert not runtime.mcp._pending
            assert runtime.mcp.clients["local"] is client
            assert runtime.interaction.submit("new topic")
            assert (await asyncio.wait_for(runtime.interaction.reply_task, 3)).accepted
            assert ("assistant", "confirmed new-result") in state.messages
            assert "old-result" not in str(state.messages)
            assert "old secret" not in str(contexts[-1])
            assert calls.read_text().splitlines() == ["echo", "echo"]
            tts.stream.assert_not_called()
        assert not runtime.mcp.clients and not runtime.mcp._pending
    await model.aclose()
    await tts.aclose()


@pytest.mark.asyncio
async def test_the_catalog_keeps_which_tools_the_server_says_only_read(local_server):
    config, _, _ = local_server
    manager = await MCPManager([config]).start()
    try:
        assert [t.original_name for t in manager.catalog.values() if t.read_only] == ["echo"]
    finally:
        await manager.aclose()
