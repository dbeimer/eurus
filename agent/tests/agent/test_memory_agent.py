import pytest

from eurus.adapters import embeddings
from eurus.agent import prompts
from eurus.agent.agent import EurusVoiceAgent
from eurus.config.settings import tool_search_options
from eurus.tools import memory_tool


@pytest.fixture
def agent(monkeypatch):
    monkeypatch.setattr(memory_tool, "MEMORY_DIR", prompts.MEMORY_DIR)
    return EurusVoiceAgent()


def prompt(agent) -> str:
    return agent._last_build[1]


@pytest.mark.asyncio
async def test_a_saved_fact_is_in_the_prompt_of_the_same_session(agent):
    await agent.rebuild()
    assert "Vive en Lima" not in prompt(agent)
    await agent.memory(None, "add", "user", "Vive en Lima")
    assert "Vive en Lima" in prompt(agent)
    await agent.memory(None, "move", "user", old_text="Lima")
    assert "Vive en Lima" not in prompt(agent)
    assert "Vive en Lima" in await agent.memory_search(None, "Lima")


@pytest.mark.asyncio
async def test_the_archive_does_not_grow_the_prompt(agent):
    await agent.rebuild()
    before = prompt(agent)
    for i in range(50):
        await agent.memory(None, "add", "archive", f"Dato número {i}")
    assert prompt(agent) == before


def test_what_is_essential_is_loaded_whole_however_long(monkeypatch):
    entries = [f"Dato esencial {i}" for i in range(200)]
    text = "".join(f"- {e}\n" for e in entries)
    (prompts.MEMORY_DIR / "USER.md").write_text(text, encoding="utf-8")
    built = prompts.build_instructions(tool_names={"memory"})
    assert len(text) > prompts.USER_MEMORY_CAP and all(e in built for e in entries)


def test_the_search_is_always_published_with_its_guidance():
    assert "memory_search" in tool_search_options({})["core"]
    assert "## Looking back" in prompts.build_instructions(tool_names={"memory_search"})
    acp = EurusVoiceAgent(native_tools=True)
    assert "memory_search" in {t.id for t in acp.tools}


def test_tool_search_and_memory_load_one_model(monkeypatch):
    loads = []
    monkeypatch.setattr(embeddings, "_loaded", {})
    monkeypatch.setattr(embeddings, "build", lambda *a: loads.append(a) or object())
    options = tool_search_options({})
    assert embeddings.factory(options, None)() is embeddings.factory(options, None)()
    assert len(loads) == 1


@pytest.mark.asyncio
async def test_a_note_goes_to_the_active_card_and_is_found_again(monkeypatch, projects):
    monkeypatch.setattr(memory_tool, "MEMORY_DIR", prompts.MEMORY_DIR)
    agent = EurusVoiceAgent(projects_dir=projects)
    agent.active_project = "ingles"
    await agent.memory(None, "add", "note", "Con «since» va el presente perfecto.", title="Since")
    assert (projects / "ingles/Since.md").exists()
    assert "- [[Since]]" in prompt(agent)
    assert "note «Since»" in await agent.memory_search(None, "presente perfecto")
    assert "Only 'add'" in await agent.memory(None, "remove", "note", old_text="Since")


@pytest.mark.asyncio
@pytest.mark.parametrize(("vault", "off", "indexed"), [(1, 0, 1), (0, 0, 0), (1, 1, 0)])
async def test_a_vault_is_indexed_from_the_start_unless_switched_off(projects, vault, off, indexed):
    if vault:
        (projects / ".obsidian").mkdir()
    agent = EurusVoiceAgent(projects_dir=projects)
    if off:
        agent.tools_off = {"memory_search"}
    await agent.on_enter()
    if agent._indexing_notes:
        await agent._indexing_notes
    await agent.on_exit()
    assert agent.notes.index.path.exists() == bool(indexed)
