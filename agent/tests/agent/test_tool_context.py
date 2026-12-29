"""The `tool_context` tool and the TOOL_CONTEXT event (design D6, D14)."""

import pytest
from livekit.agents import function_tool
from livekit.agents.llm.tool_context import find_function_tools

from eurus.agent.agent import EurusVoiceAgent
from eurus.application.events import EventBus, EventContext
from eurus.application.state import ConversationState


@function_tool()
async def client_app_restart() -> str:
    """Client tool."""
    return ""


def _names(agent):
    return {t.id for t in agent.tools}


async def _agent():
    agent = EurusVoiceAgent()
    agent.client_tools = [client_app_restart]
    agent.conversation = ConversationState()
    bus = EventBus("s")
    agent.event_context = lambda: EventContext(bus, 0)
    await agent.rebuild()
    return agent, bus.subscribe()


@pytest.mark.asyncio
async def test_enable_publishes_the_context_and_asks_for_a_chained_turn():
    agent, events = await _agent()
    assert "skill_manage" not in _names(agent) and events.queue.empty()
    out = await agent.tool_context(None, "enable", "admin")
    assert out.startswith("enabled admin: client_app_restart, skill_manage.")
    assert {"skill_manage", "client_app_restart"} <= _names(agent)
    assert agent.conversation.continue_requested
    event = events.queue.get_nowait()
    assert event.type == "TOOL_CONTEXT"
    tools = {t["name"]: t for t in event.payload.pop("tools")}
    assert tools["skill_manage"] == {
        "name": "skill_manage",
        "on": True,
        "off": False,
        "direct": False,
        "server": None,
        "contexts": ["admin"],
    }
    assert event.payload == {
        "active": ["admin"],
        "search": False,
        "added": ["admin"],
        "removed": [],
        "tools_added": ["client_app_restart", "skill_manage"],
        "tools_removed": [],
        "cause": "tool_context",
        "form": None,  # no client block
        "os": None,
    }
    assert await agent.tool_context(None, "enable", "admin") == "unchanged admin"
    assert events.queue.empty()


@pytest.mark.asyncio
async def test_unknown_context_lists_the_valid_names():
    agent, _ = await _agent()
    assert (
        await agent.tool_context(None, "enable", "fotos")
        == "error unknown-context: valid: code, pdf, reading, admin, approval, permission, project"
    )


@pytest.mark.asyncio
async def test_list_shows_state_tools_and_exclusions():
    agent, _ = await _agent()
    agent.registry.contexts["pdf"].exclude = frozenset({"client_content_close"})
    await agent.tool_context(None, "enable", "admin")
    listing = (await agent.tool_context(None, "list")).splitlines()
    assert "admin [active]: client_app_restart, skill_manage" in listing
    assert "pdf [inactive]: pdf_comments | excluded while active: client_content_close" in listing
    code = next(line for line in listing if line.startswith("code [inactive]: "))
    assert "acp_send" in code  # Eurus's own: the sessions live in the core


def test_tool_context_is_among_the_names_bootstrap_reserves_against_mcp():
    assert "tool_context" in {t.id for t in find_function_tools(EurusVoiceAgent)}


@pytest.mark.asyncio
async def test_a_tool_switched_off_is_withdrawn_saved_and_reported():
    from eurus.config import paths

    agent, events = await _agent()
    assert await agent.set_tool("get_time", False) and "get_time" not in _names(agent)
    tools = {t["name"]: t for t in events.queue.get_nowait().payload["tools"]}
    assert tools["get_time"]["off"] and not tools["get_time"]["on"]
    assert EurusVoiceAgent().tools_off == {"get_time"}  # read back from `TOOLS_OFF_PATH`
    assert paths.TOOLS_OFF_PATH.exists()
    assert await agent.set_tool("get_time", True) and "get_time" in _names(agent)
    assert not await agent.set_tool("no_such_tool", False)
    assert await agent.set_tools(["get_time", "no_such_tool"], False) == ["get_time"]
    assert "get_time" not in _names(agent)
