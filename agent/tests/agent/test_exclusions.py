"""Direct user actions: tools a context hides while active (design D11, D12; add-window-layer
D11: `client_window_close` is never excluded by default)."""

from unittest.mock import AsyncMock

import pytest
from livekit.agents import function_tool
from loguru import logger

from eurus.agent.agent import EurusVoiceAgent

CLOSERS = (
    "client_window_close",
    "client_content_close_by_source",
    "client_acp_close_panel_content",
)


def _tool(name):
    async def invoke(raw_arguments: dict) -> str:
        return "{}"

    return function_tool(invoke, raw_schema={"name": name, "parameters": {"type": "object"}})


def _names(agent):
    return {t.id for t in agent.tools}


async def _agent(exclude=None, extra=()):
    agent = EurusVoiceAgent(exclude=exclude)
    agent.client_tools = [_tool(n) for n in CLOSERS + tuple(extra)]
    await agent.rebuild()
    return agent


@pytest.mark.asyncio
async def test_pdf_hides_the_source_closer_and_returns_it_in_one_update():
    agent = await _agent()
    assert set(CLOSERS) <= _names(agent)
    agent.update_tools = AsyncMock(wraps=agent.update_tools)
    agent.registry.activate({"pdf"}, "client_content_show")
    await agent.rebuild()
    assert agent.update_tools.await_count == 1
    assert "pdf_comments" in _names(agent)
    assert "client_content_close_by_source" not in _names(agent)
    assert {"client_window_close", "client_acp_close_panel_content"} <= _names(agent)
    assert "## Actions the user does in the window" in agent.instructions
    assert "`client_content_close_by_source`" in agent.instructions
    agent.registry.release({"pdf"}, "windows.pdf")
    await agent.apply_pending()
    assert agent.update_tools.await_count == 2  # adds and removes in the same update
    assert set(CLOSERS) <= _names(agent) and "pdf_comments" not in _names(agent)
    assert "## Actions the user does in the window" not in agent.instructions


@pytest.mark.asyncio
async def test_pdf_and_code_together_keep_closing_by_window_id():
    agent = await _agent()
    agent.registry.activate({"pdf", "code"}, "x")
    await agent.rebuild()
    assert "client_window_close" in _names(agent)
    assert not {"client_content_close_by_source", "client_acp_close_panel_content"} & _names(agent)


@pytest.mark.asyncio
async def test_an_empty_list_in_the_configuration_re_enables_the_closers():
    agent = await _agent(exclude={"pdf": ()})
    agent.registry.activate({"pdf"}, "x")
    await agent.rebuild()
    assert set(CLOSERS) <= _names(agent)


@pytest.mark.asyncio
async def test_a_retired_or_unknown_excluded_name_only_warns_once():
    logs = []
    sink = logger.add(lambda message: logs.append(str(message)), level="WARNING")
    try:
        agent = await _agent(exclude={"pdf": ("client_content_close",)})
        agent.registry.activate({"pdf"}, "x")
        await agent.rebuild()
        await agent.rebuild()
    finally:
        logger.remove(sink)
    assert sum("client_content_close" in line for line in logs) == 1
    assert "client_window_close" in _names(agent)
