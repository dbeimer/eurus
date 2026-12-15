"""Real provider adapters with simulated model responses and local MCP servers."""

import asyncio
import json
from dataclasses import replace
from unittest.mock import AsyncMock, Mock

import httpx2
import pytest
from livekit.agents import AgentSession
from livekit.agents.utils import http_context
from livekit.plugins import openai
from openai import AsyncOpenAI

from eurus.application.state import ConversationState
from eurus.bootstrap.local import open_runtime
from eurus.config.settings import settings_from_dict


def sse(events):
    return "".join("data: " + json.dumps(event) + "\n\n" for event in events)


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["openai", "openai_oauth"])
async def test_pipeline_and_oauth_deliver_mcp_results_and_preserve_tools(
    local_server, monkeypatch, provider, caplog
):
    config, _, calls = local_server
    requests = []

    def respond(request):
        data = json.loads(request.content)
        requests.append(data)
        if provider == "openai":
            outputs = [m for m in data["messages"] if m.get("role") == "tool"]
            if outputs:
                assert json.loads(outputs[-1]["content"])["structuredContent"] == {"echo": "hola"}
                delta = {"content": "confirmed hola"}
                finish = "stop"
            else:
                assert any(t["function"]["name"] == "mcp_local_echo" for t in data["tools"])
                delta = {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call1",
                            "type": "function",
                            "function": {"name": "mcp_local_echo", "arguments": '{"text":"hola"}'},
                        }
                    ]
                }
                finish = "tool_calls"
            events = [
                {
                    "id": "chat1",
                    "object": "chat.completion.chunk",
                    "created": 1,
                    "model": "test",
                    "choices": [{"index": 0, "delta": delta, "finish_reason": None}],
                },
                {
                    "id": "chat1",
                    "object": "chat.completion.chunk",
                    "created": 1,
                    "model": "test",
                    "choices": [{"index": 0, "delta": {}, "finish_reason": finish}],
                },
            ]
        else:
            outputs = [m for m in data["input"] if m.get("type") == "function_call_output"]
            if outputs:
                assert json.loads(outputs[-1]["output"])["structuredContent"] == {"echo": "hola"}
                item = {
                    "id": "msg1",
                    "type": "message",
                    "role": "assistant",
                    "status": "completed",
                    "content": [
                        {"type": "output_text", "text": "confirmed hola", "annotations": []}
                    ],
                }
            else:
                assert any(t["name"] == "mcp_local_echo" for t in data["tools"])
                item = {
                    "type": "function_call",
                    "id": "fc1",
                    "call_id": "call1",
                    "name": "mcp_local_echo",
                    "arguments": '{"text":"hola"}',
                    "status": "completed",
                }
            response = {
                "id": "resp1",
                "object": "response",
                "created_at": 1,
                "model": "test",
                "status": "completed",
                "output": [item],
                "parallel_tool_calls": True,
                "tool_choice": "auto",
                "tools": [],
                "usage": None,
                "error": None,
                "incomplete_details": None,
                "instructions": None,
                "metadata": {},
                "temperature": 1,
                "top_p": 1,
            }
            events = [
                {
                    "type": "response.created",
                    "sequence_number": 0,
                    "response": dict(response, output=[], status="in_progress"),
                },
                {
                    "type": "response.output_item.done",
                    "sequence_number": 1,
                    "output_index": 0,
                    "item": item,
                },
            ]
            if outputs:
                events.append(
                    {
                        "type": "response.output_text.delta",
                        "sequence_number": 2,
                        "item_id": "msg1",
                        "output_index": 0,
                        "content_index": 0,
                        "delta": "confirmed hola",
                        "logprobs": [],
                    }
                )
            events.append(
                {"type": "response.completed", "sequence_number": 3, "response": response}
            )
        return httpx2.Response(
            200, headers={"content-type": "text/event-stream"}, content=sse(events)
        )

    client = AsyncOpenAI(
        api_key="unused", http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(respond))
    )
    if provider == "openai_oauth":
        from eurus.adapters.auth import openai_oauth

        monkeypatch.setattr(openai_oauth.OAuthTokens, "token", AsyncMock(return_value="unused"))
        monkeypatch.setattr(openai_oauth, "AsyncOpenAI", lambda **kwargs: client)
        model = await openai_oauth.create_oauth_llm("test")
    else:
        model = openai.LLM(model="test", client=client)
    tts = openai.TTS(api_key="unused")
    monkeypatch.setattr(tts, "stream", Mock(side_effect=AssertionError("TTS in text mode")))
    session = AgentSession(llm=model, tts=tts)
    monkeypatch.setattr(
        "eurus.adapters.livekit.factory.create_session", AsyncMock(return_value=session)
    )
    settings = replace(settings_from_dict({"voice": {"mode": "pipeline"}}), mcp_servers=(config,))
    state = ConversationState(interaction_mode="text", state="listening")
    try:
        async with http_context.open():
            async with open_runtime(settings, state=state) as runtime:
                await runtime.start(runtime.agent)
                assert runtime.interaction.submit("echo hola")
                result = await asyncio.wait_for(runtime.interaction.reply_task, 8)
                assert result.accepted, result
                assert ("assistant", "confirmed hola") in state.messages
                assert calls.read_text().splitlines() == ["echo"]
                assert {"get_time", "terminal", "mcp_local_echo"} <= {
                    tool.id for tool in runtime.agent.tools
                }
                tts.stream.assert_not_called()
                # Mode changes retain the same catalog, without generating speech.
                assert runtime.interaction.set_mode("voice")
                assert (await runtime.interaction.task).accepted
                assert runtime.interaction.set_mode("text")
                assert (await runtime.interaction.task).accepted
                assert runtime.interaction.launch("reset")
                assert (await asyncio.wait_for(runtime.interaction.task, 3)).accepted
                assert not state.messages
                assert runtime.interaction.submit("echo again")
                assert (await asyncio.wait_for(runtime.interaction.reply_task, 8)).accepted
                assert calls.read_text().splitlines() == ["echo", "echo"]
                assert len(requests) == 4
    finally:
        await session.aclose()
        await model.aclose()
        await tts.aclose()
        await client.close()


@pytest.mark.asyncio
async def test_realtime_protocol_delivers_mcp_result_without_audio(local_server, monkeypatch):
    from types import SimpleNamespace

    from livekit.agents.llm._realtime.openai import RealtimeSession
    from openai.types.realtime import RealtimeConversationItemFunctionCall

    config, _, calls = local_server
    monkeypatch.setattr(RealtimeSession, "_main_task", AsyncMock())
    events = []
    replies = []

    def send(stream, event):
        event = event if isinstance(event, dict) else event.model_dump(exclude_none=True)
        events.append(event)
        kind = event["type"]
        if kind == "conversation.item.create":
            item = event["item"]
            # Reuse the SDK's protocol acknowledgement and remote-context bookkeeping.
            from openai.types.realtime import ConversationItemAdded

            # Construct union members through the real protocol model.
            acknowledgement = ConversationItemAdded.model_validate(
                {
                    "event_id": "ack",
                    "type": "conversation.item.added",
                    "item": item,
                    "previous_item_id": event.get("previous_item_id")
                    if event.get("previous_item_id") != "root"
                    else None,
                }
            )
            stream._handle_conversion_item_added(acknowledgement)
        elif kind == "conversation.item.delete":
            stream._handle_conversion_item_deleted(SimpleNamespace(item_id=event["item_id"]))
        elif kind == "response.create":

            def complete():
                number = len(replies) + 1
                replies.append(stream.chat_ctx.copy())
                response = SimpleNamespace(
                    id=f"resp{number}", metadata=event["response"]["metadata"]
                )
                stream._handle_response_created(SimpleNamespace(response=response))
                outputs = [
                    item for item in stream.chat_ctx.items if item.type == "function_call_output"
                ]
                if not outputs:
                    item = RealtimeConversationItemFunctionCall(
                        type="function_call",
                        id=f"fc{number}",
                        call_id=f"call{number}",
                        name="mcp_local_echo",
                        arguments='{"text":"hola"}',
                    )
                    stream._handle_conversion_item_added(
                        SimpleNamespace(
                            item=item,
                            previous_item_id=stream._remote_chat_ctx.tail_id,
                        )
                    )
                    stream._handle_response_output_item_done(SimpleNamespace(item=item))
                else:
                    assert json.loads(outputs[-1].output)["structuredContent"] == {"echo": "hola"}
                    item = SimpleNamespace(id=f"msg{number}", type="message")
                    stream._handle_response_output_item_added(SimpleNamespace(item=item))
                    stream._handle_response_content_part_added(
                        SimpleNamespace(
                            item_id=item.id,
                            part=SimpleNamespace(type="text"),
                        )
                    )
                    stream._handle_response_text_delta(
                        SimpleNamespace(item_id=item.id, delta="confirmed hola")
                    )
                    stream._handle_response_output_item_done(SimpleNamespace(item=item))
                stream._handle_response_done(
                    SimpleNamespace(
                        response=SimpleNamespace(
                            id=response.id,
                            status="completed",
                            usage=None,
                        )
                    )
                )

            asyncio.get_running_loop().call_soon(complete)

    monkeypatch.setattr(RealtimeSession, "send_event", send)
    model = openai.realtime.RealtimeModel(api_key="unused", modalities=["text"])
    session = AgentSession(llm=model)
    monkeypatch.setattr(
        "eurus.adapters.livekit.factory.create_session", AsyncMock(return_value=session)
    )
    state = ConversationState(interaction_mode="text", state="listening")
    settings = replace(settings_from_dict({}), mcp_servers=(config,))
    try:
        async with http_context.open():
            async with open_runtime(settings, state=state) as runtime:
                await runtime.start(runtime.agent)
                assert runtime.interaction.submit("echo hola")
                result = await asyncio.wait_for(runtime.interaction.reply_task, 8)
                assert result.accepted, result
                assert calls.read_text().splitlines() == ["echo"]
                assert ("assistant", "confirmed hola") in state.messages
                assert len(replies) == 2
                assert any(
                    "mcp_local_echo" in json.dumps(event)
                    for event in events
                    if event["type"] == "session.update"
                )
                assert model._opts.modalities == ["text"]
                assert runtime.interaction.set_mode("voice")
                assert (await runtime.interaction.task).accepted
                assert runtime.interaction.set_mode("text")
                assert (await runtime.interaction.task).accepted
                assert model._opts.modalities == ["text"]
                assert runtime.interaction.launch("reset")
                assert (await asyncio.wait_for(runtime.interaction.task, 3)).accepted
                assert runtime.interaction.submit("new conversation")
                assert (await asyncio.wait_for(runtime.interaction.reply_task, 8)).accepted
                assert calls.read_text().splitlines() == ["echo", "echo"]
    finally:
        await session.aclose()
        await model.aclose()
