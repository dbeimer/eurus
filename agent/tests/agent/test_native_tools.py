import os

import pytest

from eurus.agent.agent import NATIVE_TOOLS, EurusVoiceAgent
from eurus.agent.guidance import NATIVE_TOOLS_GUIDANCE, TASKS_GUIDANCE
from eurus.config.settings import tool_search_options
from eurus.tools import skills_tool


@pytest.mark.asyncio
async def test_an_acp_brain_gets_only_what_it_lacks():
    normal, acp = (EurusVoiceAgent(native_tools=n) for n in (False, True))
    for agent in (normal, acp):
        native = agent is acp
        assert ("terminal" in {t.id for t in agent.tools}) is not native
        assert ("## Terminal" in agent.instructions) is not native
    await normal.rebuild()
    await acp.rebuild()
    gone = set(normal.candidates()) - set(acp.candidates())
    assert gone == NATIVE_TOOLS - {"script_run", "skill_build"}
    assert {"memory", "project", "recall", "acp_create_session"} <= {t.id for t in acp.tools}
    for text in ("## Terminal", "## Web search", "## Skills", "skill_manage", "(terminal, files"):
        assert text in normal.instructions and text not in acp.instructions
    assert "## Your own tools" in acp.instructions
    assert "## Your own tools" not in normal.instructions
    options = tool_search_options({"enabled": True})
    searching = EurusVoiceAgent(native_tools=True, tool_search=options)
    assert not searching.search.enabled
    await searching.configure_tool_search(options)
    assert not searching.search.enabled


@pytest.mark.asyncio
async def test_with_tool_search_an_acp_brain_keeps_loaded_only_the_direct_tools():
    names = {"memory", "acp_send", "mcp_cua_driver_click_1"}
    off = EurusVoiceAgent(native_tools=True)
    assert off.eager_tools(names) is None  # switch off: every tool, as before
    options = tool_search_options({"enabled": True, "core": ["memory"]})
    on = EurusVoiceAgent(native_tools=True, tool_search=options)
    assert on.eager_tools(names) == {"memory"}
    on.registry.activate({"code"}, "test")  # a live context's tools stay loaded too
    assert on.eager_tools(names) == {"memory", "acp_send"}
    await on.configure_tool_search(tool_search_options({}))
    assert on.eager_tools(names) is None
    assert EurusVoiceAgent(tool_search=options).eager_tools(names) is None  # not an ACP brain


def test_big_work_is_handed_to_a_session():
    assert "not to do their work" in TASKS_GUIDANCE
    assert "before doing or delegating" not in TASKS_GUIDANCE
    assert "(see Tasks)" in NATIVE_TOOLS_GUIDANCE


def test_the_skills_folder_follows_the_ones_switched_on(tmp_path, monkeypatch):
    source = tmp_path / "skills"
    for name in ("uno", "grupo/dos"):
        (source / name).mkdir(parents=True)
        (source / name / "SKILL.md").write_text("---\nname: x\ndescription: y\n---\nPasos.")
    monkeypatch.setattr(skills_tool, "SKILLS_DIR", source)
    off = set()
    monkeypatch.setattr(skills_tool, "skills_off", lambda: off)
    root = tmp_path / "root"
    skills_tool.link_skills(root)
    assert sorted(os.listdir(root / ".agents/skills")) == ["dos", "uno"]
    assert (root / "skills/dos/SKILL.md").is_file() and (root / ".claude-plugin").is_dir()
    off.add("uno")
    skills_tool.link_skills(root)
    assert os.listdir(root / "skills") == ["dos"] and (source / "uno/SKILL.md").is_file()
