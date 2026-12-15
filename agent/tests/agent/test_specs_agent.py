"""Specs: the window focus read on demand (`specs_focus`); `rebuild` is the one path for tools."""

import json
from types import SimpleNamespace

import pytest
from livekit.agents import function_tool

from eurus.agent.agent import EurusVoiceAgent
from eurus.agent.prompts import build_instructions


def _names(agent):
    return {t.id for t in agent.tools}


@pytest.mark.asyncio
async def test_rebuild_publishes_acp_voice_tools_as_candidates_and_swaps_client_tools():
    agent = EurusVoiceAgent()

    @function_tool()
    async def acp_choose(option_id: str) -> str:
        """Pick a permission option."""
        return option_id

    @function_tool()
    async def client_x_y() -> str:
        """Client tool."""
        return ""

    @function_tool()
    async def skill_build(skill: str, task: str) -> str:
        """Build a skill script."""
        return ""

    agent.acp = SimpleNamespace(
        tools=[acp_choose], skill_build_tool=skill_build
    )  # not in any context: general
    agent.client_tools = [client_x_y]
    await agent.rebuild()
    await agent.rebuild()
    assert {"acp_choose", "client_x_y"} <= _names(agent)
    agent.client_tools = []
    await agent.rebuild()
    assert "client_x_y" not in _names(agent)
    assert "acp_choose" in _names(agent)


FOCUS = {
    "root": "/tmp/assistant",
    "project": "assistant",
    "tree": "openspec",
    "change": "add-spec-browser",
    "artifact": "tasks",
    "status": "in-progress",
    "done": 13,
    "total": 19,
}
FOCUS_LINE = "Foco en specs: assistant/openspec/add-spec-browser · tasks · 13/19 (in-progress)"


@pytest.mark.asyncio
async def test_focus_stays_out_of_the_prompt_and_specs_focus_reads_it():
    from livekit.agents.llm import ToolContext

    from eurus.tools.specs_tool import focus_line

    assert focus_line(FOCUS) == FOCUS_LINE
    assert focus_line({"root": "/x", "project": "x"}) == "Foco en specs: proyecto x (sin selección)"
    agent = EurusVoiceAgent()
    tool = ToolContext(agent.base_tools).function_tools["specs_focus"]
    assert (await tool(None)).startswith("no focus")
    agent.spec_focus = FOCUS
    await agent.rebuild()
    assert "Foco en specs" not in agent.instructions  # never in the prompt: keeps the cache
    reply = json.loads(await tool(None))
    assert reply["line"] == FOCUS_LINE and reply["change"] == "add-spec-browser"


def test_specs_guidance_only_with_a_specs_client_and_delegation_only_with_code_agents():
    assert "## Specs (OpenSpec)" not in build_instructions()
    section = lambda prompt: prompt.split("## Specs (OpenSpec)")[1].split("\n## ")[0]  # noqa: E731
    plain = section(build_instructions(specs=True))
    assert "client_specs_list" in plain and "acp_create_session" not in plain
    assert "acp_create_session" in section(build_instructions(specs=True, code_agents=True))
