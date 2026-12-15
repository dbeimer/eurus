"""`rebuild()` publishes from the context registry and skips updates without differences."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from livekit.agents import function_tool
from livekit.agents.llm.tool_context import find_function_tools

from eurus.agent.agent import EurusVoiceAgent
from eurus.agent.prompts import build_instructions

SPECIFIC = {"pdf_comments", "skill_manage"}  # own tools that live in a context (design D3)


def _names(agent):
    return {t.id for t in agent.tools}


@function_tool()
async def client_x_y() -> str:
    """Client tool."""
    return ""


@pytest.mark.asyncio
async def test_no_active_context_publishes_the_generals_with_and_without_client_tools():
    agent = EurusVoiceAgent()
    own = _names(agent) - SPECIFIC
    await agent.rebuild()
    assert _names(agent) == own
    agent.client_tools = [client_x_y]
    await agent.rebuild()
    assert _names(agent) == own | {"client_x_y"}
    agent.client_tools = []
    await agent.rebuild()
    assert _names(agent) == own


@pytest.mark.asyncio
async def test_rebuild_without_changes_sends_nothing():
    agent = EurusVoiceAgent()
    agent.update_tools = AsyncMock(wraps=agent.update_tools)
    agent.update_instructions = AsyncMock(wraps=agent.update_instructions)
    await agent.rebuild()
    await agent.rebuild()
    assert agent.update_tools.await_count == 0  # the constructor already published the generals
    assert agent.update_instructions.await_count == 0
    agent.client_tools = [client_x_y]
    await agent.rebuild()
    await agent.rebuild()
    assert agent.update_tools.await_count == 1


@pytest.mark.asyncio
async def test_concurrent_rebuilds_do_not_interleave():
    agent = EurusVoiceAgent()
    order = []
    real = agent.update_tools

    async def slow(tools):
        order.append("start")
        await asyncio.sleep(0.01)
        await real(tools)
        order.append("end")

    agent.update_tools = slow
    agent.client_tools = [client_x_y]
    first = asyncio.create_task(agent.rebuild())
    await asyncio.sleep(0)
    agent.client_tools = []
    await asyncio.gather(first, agent.rebuild())
    assert order[:2] == ["start", "end"] and len(order) % 2 == 0
    assert "client_x_y" not in _names(agent)


def test_default_guidance_comes_from_the_agent_tools_themselves():
    own = {t.id for t in find_function_tools(EurusVoiceAgent)}
    assert {"memory", "skill_view", "terminal", "web_search", "look_at_screen"} <= own
    assert build_instructions() == build_instructions(tool_names=own)
    assert "## Terminal" in build_instructions() or "terminal" in build_instructions()
    assert "web_search" not in build_instructions(tool_names=own - {"web_search"})
