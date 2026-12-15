"""`project` tool in the agent: activate, switch, deactivate, reset and edits on disk."""

import json
import os
from types import SimpleNamespace

import pytest

from eurus.agent.agent import EurusVoiceAgent
from eurus.application.events import EventBus, EventContext
from eurus.bootstrap.local import reset_contexts
from eurus.config import paths


async def make(projects):
    agent = EurusVoiceAgent(projects_dir=projects)
    bus = EventBus("s")
    agent.event_context = lambda: EventContext(bus, 0)
    await agent.rebuild()
    return agent, bus.subscribe()


def drain(events):
    out = []
    while not events.queue.empty():
        out.append(events.queue.get_nowait())
    return out


def instructions(agent):
    return agent._last_build[1]


@pytest.mark.asyncio
async def test_activate_by_alias_loads_the_card_and_the_context(projects):
    agent, events = await make(projects)
    drain(events)
    out = json.loads(await agent._project("activate", "el curso", "", "", "", ""))
    assert out["ok"] and out["name"] == "ingles"
    assert "\n<active_project>\n" in instructions(
        agent
    ) and "Primera tarea de ingles" in instructions(agent)
    assert paths.ACTIVE_PROJECT_PATH.read_text() == "ingles"
    seen = {e.type: e.payload for e in drain(events)}
    assert (
        seen["TOOL_CONTEXT"]["added"] == ["project"] and seen["TOOL_CONTEXT"]["cause"] == "project"
    )
    attached = seen["CONTEXT_ATTACHED"]
    assert attached["kind"] == "file" and attached["source"] == "project:ingles"


@pytest.mark.asyncio
async def test_switching_keeps_only_the_new_card(projects):
    agent, _ = await make(projects)
    await agent._project("activate", "ingles", "", "", "", "")
    await agent._project("activate", "tesis", "", "", "", "")
    text = instructions(agent)
    assert "Primera tarea de tesis" in text and "Primera tarea de ingles" not in text


@pytest.mark.asyncio
async def test_ambiguous_and_unknown_do_not_activate(projects):
    agent, _ = await make(projects)
    out = json.loads(await agent._project("activate", "el blog", "", "", "", ""))
    assert out["code"] == "ambiguous" and out["candidates"] == ["blog-a", "blog-b"]
    out = json.loads(await agent._project("activate", "nada", "", "", "", ""))
    assert out["code"] == "unknown_project"
    assert agent.active_project is None and "active_project" not in agent.registry.active


@pytest.mark.asyncio
async def test_deactivate_removes_block_and_file(projects):
    agent, _ = await make(projects)
    await agent._project("activate", "ingles", "", "", "", "")
    await agent._project("deactivate", "", "", "", "", "")
    assert "\n<active_project>\n" not in instructions(agent)
    assert not paths.ACTIVE_PROJECT_PATH.exists()


@pytest.mark.asyncio
async def test_closing_the_active_card_deactivates_it(projects):
    agent, _ = await make(projects)
    await agent._project("activate", "ingles", "", "", "", "")
    await agent._project("patch", "ingles", "", "", "estado", "cerrado")
    assert agent.active_project is None and "\n<active_project>\n" not in instructions(agent)


@pytest.mark.asyncio
async def test_reset_drops_the_card_but_keeps_the_file_and_offers_it(projects):
    agent, _ = await make(projects)
    await agent._project("activate", "ingles", "", "", "", "")
    await reset_contexts(SimpleNamespace(agent=agent))()
    text = instructions(agent)
    assert "\n<active_project>\n" not in text and "Last project card" in text
    assert paths.ACTIVE_PROJECT_PATH.read_text() == "ingles"


@pytest.mark.asyncio
async def test_edit_on_disk_reaches_the_prompt_on_the_next_turn(projects):
    agent, _ = await make(projects)
    await agent._project("activate", "ingles", "", "", "", "")
    path = projects / "ingles" / "PROJECT.md"
    path.write_text(path.read_text().replace("Primera", "Segunda"), encoding="utf-8")
    os.utime(path, ns=(1, 2_000_000_000))  # a distinct mtime whatever the clock resolution
    await agent.on_user_turn_completed(None, SimpleNamespace(text_content="hola", content=[]))
    assert "Segunda tarea de ingles" in instructions(agent)
