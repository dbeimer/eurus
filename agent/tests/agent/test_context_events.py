"""`PROMPT_BUILT` and `CONTEXT_ATTACHED` reach the bus with what the model got, never pixels."""

import pytest

from eurus.agent.agent import EurusVoiceAgent
from eurus.application import event_types as ET
from eurus.application.events import EventBus, EventContext


async def _agent():
    bus = EventBus("s")
    seen = []
    bus.subscribe(None)
    original = bus.emit

    async def emit(kind, payload, **kw):
        seen.append((kind, payload))
        return await original(kind, payload, **kw)

    bus.emit = emit
    agent = EurusVoiceAgent()
    agent.event_context = lambda: EventContext(bus, 1)
    return agent, seen


def _of(seen, kind):
    return [p for k, p in seen if k == kind]


@pytest.mark.asyncio
async def test_prompt_built_only_when_instructions_change():
    agent, seen = await _agent()
    await agent.rebuild()
    await agent.rebuild()
    assert _of(seen, ET.PROMPT_BUILT) == []  # same prompt as the constructor's
    agent.registry.activate(["code"], "test")
    await agent.rebuild()
    await agent.rebuild()
    (event,) = _of(seen, ET.PROMPT_BUILT)
    assert event["cause"] == "test" and event["text"] == agent._last_build[1]
    names = {b["name"] for b in event["blocks"]}
    assert "CODE_AGENTS_GUIDANCE" in names and "SOUL" in names
    first = event["blocks"][0]
    assert event["text"][first["start"] : first["end"]].startswith("#")


@pytest.mark.asyncio
async def test_context_attached_for_files_and_images():
    agent, seen = await _agent()
    await agent.attach_names(["a.pdf", "b.txt"])
    await agent._attach("data:image/png;base64,AAAA", source="x.png")
    events = _of(seen, ET.CONTEXT_ATTACHED)
    assert [(e["kind"], e["source"]) for e in events] == [
        ("file", "a.pdf"),
        ("file", "b.txt"),
        ("image", "x.png"),
    ]
    assert events[2]["bytes"] == 3 and "AAAA" not in str(events)


@pytest.mark.asyncio
async def test_images_arriving_together_all_stay():
    import asyncio

    agent, _ = await _agent()
    write = agent.update_chat_ctx

    async def slow(ctx):  # the real one awaits too: another image could copy the old context
        await asyncio.sleep(0.01)
        await write(ctx)

    agent.update_chat_ctx = slow
    before = len(agent.chat_ctx.items)
    await asyncio.gather(
        *(agent._attach(f"data:image/png;base64,AAA{i}", source=f"{i}.png") for i in range(3))
    )
    assert len(agent.chat_ctx.items) == before + 3
