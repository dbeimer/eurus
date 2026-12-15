"""Tools published by id (add-window-layer D8)."""

from unittest.mock import AsyncMock

import pytest
from livekit.agents import function_tool

from eurus.agent.agent import EurusVoiceAgent
from eurus.agent.contexts import Context


def raw_tool(name: str):
    async def invoke(raw_arguments: dict) -> str:
        return "ok"

    schema = {"name": name, "description": "d", "parameters": {"type": "object"}}
    return function_tool(invoke, raw_schema=schema)


@pytest.mark.asyncio
async def test_same_name_from_mcp_and_client_is_published_once(monkeypatch):
    warnings = []
    monkeypatch.setattr(
        "eurus.agent.agent.logger.warning",
        lambda message, *args: "published once" in message and warnings.append(args),
    )
    mcp = raw_tool("client_content_show")
    agent = EurusVoiceAgent(tools=[mcp])
    client = raw_tool("client_content_show")
    agent.client_tools = [client]
    await agent.rebuild()
    await agent.rebuild()
    published = [t for t in agent.tools if t.id == "client_content_show"]
    assert published == [client]  # the client registered first wins over MCP
    assert warnings == [("client_content_show",)]


@pytest.mark.asyncio
async def test_only_a_different_set_is_published_and_its_diff_reported(monkeypatch):
    events = []

    async def emit(name, payload):
        events.append(payload)

    monkeypatch.setattr("eurus.agent.agent.emit", emit)
    agent = EurusVoiceAgent()
    agent.client_tools = [raw_tool("client_content_update"), raw_tool("client_window_close")]
    agent.registry.register(
        Context("content", frozenset({"client_content_update"}), state_key="windows.content")
    )
    agent.registry.assign("pdf", {"client_content_update"})
    await agent.rebuild()
    agent.update_tools = AsyncMock(wraps=agent.update_tools)
    agent.registry.set_state("d", "windows.content", 1)
    await agent.rebuild()
    assert events[-1]["tools_added"] == ["client_content_update"]  # only what was missing
    agent.registry.set_state("d", "windows.pdf", 1)  # the first PDF
    await agent.rebuild()
    assert set(events[-1]["tools_added"]) == {"pdf_comments"} | (
        {"reading"} if agent.reader else set()
    )
    calls = agent.update_tools.await_count
    agent.registry.set_state("d", "windows.pdf", 2)  # a second PDF: nothing to publish
    await agent.rebuild()
    assert agent.update_tools.await_count == calls
    names = [t.id for t in agent.tools]
    assert names.count("client_content_update") == 1  # in `content` and `pdf`
