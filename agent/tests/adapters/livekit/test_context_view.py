import asyncio
import json
from types import SimpleNamespace

import pytest

from eurus.adapters.livekit.context_view import PART_CHARS, ContextView
from eurus.application import event_types as ET
from eurus.application.events import EventBus


def make_view(*, bound=True, fail=False):
    bus = EventBus("s")
    view = ContextView(bus)
    sent = []

    async def perform_rpc(**kw):
        if fail:
            raise TimeoutError("vencido")
        sent.append(json.loads(kw["payload"]))
        return ""

    room = SimpleNamespace(local_participant=SimpleNamespace(perform_rpc=perform_rpc))
    if bound:
        view.bind(room, "desktop")
    bus.subscribe(view.on_event)
    return bus, view, sent


async def settle():
    await asyncio.sleep(0.05)


@pytest.mark.asyncio
async def test_each_event_is_one_rpc_in_order():
    bus, _, sent = make_view()
    for kind in (ET.CONTEXT_ATTACHED, ET.TOOL_CONTEXT, ET.MEMORY_UPDATED, ET.TOOL_CALLED):
        await bus.emit(kind, {"x": 1})
    await settle()
    assert [m["event"] for m in sent] == [
        ET.CONTEXT_ATTACHED,
        ET.TOOL_CONTEXT,
        ET.MEMORY_UPDATED,
    ]  # TOOL_CALLED is not context
    assert all(m["at"] and m["payload"] == {"x": 1} for m in sent)


@pytest.mark.asyncio
async def test_a_long_prompt_arrives_in_parts_that_rebuild_it():
    bus, _, sent = make_view()
    text = "línea del prompt\n" * 2500  # ~40 KiB with accents
    await bus.emit(ET.PROMPT_BUILT, {"text": text, "blocks": [], "cause": "x", "notes": []})
    await settle()
    assert len(sent) > 1 and {p["count"] for p in sent} == {len(sent)}
    assert len({p["id"] for p in sent}) == 1 and [p["index"] for p in sent] == list(
        range(len(sent))
    )
    assert all(len(p["part"]) <= PART_CHARS for p in sent)
    message = json.loads("".join(p["part"] for p in sent))
    assert message["event"] == ET.PROMPT_BUILT and message["payload"]["text"] == text


@pytest.mark.asyncio
async def test_without_a_bound_client_nothing_is_sent_but_the_state_is_kept():
    bus, view, sent = make_view(bound=False)
    await bus.emit(ET.CONTEXT_ATTACHED, {"kind": "file", "source": "a"})
    await settle()
    assert sent == [] and len(view.attached) == 1


@pytest.mark.asyncio
async def test_a_failing_rpc_only_warns():
    bus, _, _ = make_view(fail=True)
    warnings = []
    from loguru import logger

    sink = logger.add(lambda m: warnings.append(str(m)), level="WARNING")
    try:
        await bus.emit(ET.TOOL_CONTEXT, {})
        await bus.emit(ET.TOOL_CONTEXT, {})  # the next event still goes through
        await settle()
    finally:
        logger.remove(sink)
    assert len(warnings) == 2 and "Context view" in warnings[0]


@pytest.mark.asyncio
async def test_reset_empties_attachments_and_snapshot_replays_the_rest():
    bus, view, sent = make_view()
    await bus.emit(ET.PROMPT_BUILT, {"text": "p", "blocks": [], "cause": "", "notes": []})
    await bus.emit(ET.CONTEXT_ATTACHED, {"kind": "image", "source": "screen"})
    await settle()
    sent.clear()
    reply = await view._snapshot(None)
    await settle()
    assert json.loads(reply) == {"ok": True}
    assert [(m["event"], m["replay"]) for m in sent] == [
        (ET.PROMPT_BUILT, True),
        ("SKILLS", True),
        ("TOOL_GROUPS", True),
        (ET.CONTEXT_ATTACHED, True),
    ]
    await view.reset()
    await settle()
    assert view.attached == []
    assert [m["event"] for m in sent[-2:]] == [ET.CONVERSATION_RESET, "SKILLS"]
    assert view.prompt is not None  # the prompt stays until the next rebuild


@pytest.mark.asyncio
async def test_skills_are_listed_as_loaded_waiting_or_off(monkeypatch, tmp_path):
    from eurus.tools import skills_tool

    monkeypatch.setattr(skills_tool, "SKILLS_DIR", tmp_path)
    for name in ("alfa", "beta", "gama"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "SKILL.md").write_text(f"---\nname: {name}\ndescription: d\n---\nx")
    bus, view, sent = make_view()
    assert skills_tool.set_skill("gama", False) and not skills_tool.set_skill("nadie", False)
    assert "gama" not in skills_tool.build_skills_index()
    await bus.emit(ET.SKILL_LOADED, {"skill": "alfa", "size": 1})
    await settle()
    last = sent[-1]["payload"]
    assert (last["change"], last["skill"]) == (ET.SKILL_LOADED, "alfa")
    assert [(s["name"], s["loaded"], s["off"]) for s in last["skills"]] == [
        ("alfa", True, False),
        ("beta", False, False),
        ("gama", False, True),
    ]
    await view.reset()
    await settle()
    assert not any(s["loaded"] for s in sent[-1]["payload"]["skills"])
