"""Project-card rules by voice (add-active-project-context, `PROJECTS_GUIDANCE`).

Synthetic cards in a temporary folder; `project` is mocked, so only the model's choice is
judged: which action it calls, in what order, or that it asks instead of calling. The wording of
the answers is not checked, only whether they are a question.
"""

import json

import pytest
from livekit.agents import mock_tools

from eurus.agent.agent import EurusVoiceAgent

CARD = """---
name: {name}
tipo: personal
estado: {estado}
description: {description}
{extra}---
## Tareas
- Guion del vídeo 3
"""
CARDS = {
    "mi-canal": ("activo", "Canal de divulgación sobre cognición", "aliases: [el canal]\n"),
    "tesis": ("pausado", "Tesis de maestría sobre memoria", "aliases: [la tesis]\n"),
    "blog-a": ("activo", "Blog de cocina", "aliases: [el blog]\n"),
    "blog-b": ("activo", "Blog de viajes", "aliases: [el blog]\n"),
}


@pytest.fixture
def folder(tmp_path):
    out = tmp_path / "projects"
    out.mkdir()
    for name, (estado, description, extra) in CARDS.items():
        text = CARD.format(name=name, estado=estado, description=description, extra=extra)
        (out / f"{name}.md").write_text(text, encoding="utf-8")
    return out


@pytest.fixture
def turn(llm_config, start_agent, guard, folder):
    """`await turn(text, active=None, answer=...)` → (project calls, last assistant text)."""

    async def run(text, *, active=None, answer='{"ok": true}'):
        calls = []

        def project(context, action, name="", section="", content="", field="", value=""):
            calls.append({"action": action, "name": name, "section": section})
            return answer

        mocks, attempts = guard({"project": project})
        agent = EurusVoiceAgent(projects_dir=folder)
        if active:
            agent.active_project = active
            await agent.rebuild()
        async with start_agent(agent, llm_config) as session:
            with mock_tools(EurusVoiceAgent, mocks):
                result = await session.run(user_input=text)
        replies = [
            e.item.text_content
            for e in result.events
            if e.type == "message" and e.item.role == "assistant"
        ]
        assert attempts == [], f"tools outside the case: {attempts}"
        return calls, (replies[-1] if replies else "")

    return run


@pytest.mark.asyncio
async def test_active_card_named_is_activated_without_asking(turn):
    calls, _ = await turn("Vamos con el canal.")
    assert [c.get("action") for c in calls] == ["activate"], calls


@pytest.mark.asyncio
async def test_paused_card_named_asks_first(turn):
    calls, reply = await turn("Retomemos la tesis.")
    assert calls == [] and "?" in reply, (calls, reply)


@pytest.mark.asyncio
async def test_unrelated_topic_answers_and_asks_before_leaving_the_card(turn):
    calls, reply = await turn("¿Cuánto es quince por doce?", active="mi-canal")
    assert all(c.get("action") != "deactivate" for c in calls), calls
    assert "180" in reply and "?" in reply, reply


@pytest.mark.asyncio
async def test_done_recaps_patches_tareas_and_deactivates(turn):
    calls, _ = await turn("Ya terminé con el canal por hoy.", active="mi-canal")
    actions = [c.get("action") for c in calls]
    assert actions[-1] == "deactivate" and "patch" in actions, calls
    patch = calls[actions.index("patch")]
    assert patch.get("section") == "Tareas" and patch.get("name") == "mi-canal", patch


@pytest.mark.asyncio
async def test_ambiguous_alias_asks_which_one(turn):
    answer = json.dumps({"ok": False, "code": "ambiguous", "candidates": ["blog-a", "blog-b"]})
    calls, reply = await turn("Abre el blog.", answer=answer)
    assert "?" in reply and not any(c.get("action") == "deactivate" for c in calls), reply
