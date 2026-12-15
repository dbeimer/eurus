"""`build_prompt` returns the blocks of the prompt; their join is the published text."""

import pytest

from eurus.agent import prompts

NAMES = {"tool_names": {"memory", "terminal", "look_at_screen"}}


@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        {"contexts": {"code"}, "code_agents": True},
        {"contexts": {"pdf", "reading"}, "specs": True, "windows": True},
        {"tts_provider": "elevenlabs"},
    ],
)
def test_blocks_join_into_the_same_text(kwargs):
    (prompts.MEMORY_DIR / "USER.md").write_text("- Name: Ana\n", encoding="utf-8")
    (prompts.MEMORY_DIR / "MEMORY.md").write_text("- uno\n- dos\n", encoding="utf-8")
    text, blocks = prompts.build_prompt(**NAMES, **kwargs)
    assert (
        "\n\n".join(b.text for b in blocks) == text == prompts.build_instructions(**NAMES, **kwargs)
    )
    by_name = {b.name: b for b in blocks}
    assert by_name["SOUL"].layer == "stable" and by_name["SOUL"].source == "SOUL.md"
    assert (by_name["USER"].layer, by_name["USER"].cap) == ("volatile", prompts.USER_MEMORY_CAP)
    assert by_name["MEMORY"].used == len("uno\n§\ndos")
    assert by_name["MEMORY"].cap == prompts.GLOBAL_MEMORY_CAP
    assert ("CODE_AGENTS_GUIDANCE" in by_name) == ("code" in kwargs.get("contexts", ()))


def test_context_view_line_only_with_the_tool_published():
    without = prompts.build_instructions(tool_names={"memory"})
    with_tool = prompts.build_instructions(tool_names={"client_context_show"})
    assert "client_context_show" not in without
    assert "client_context_show" in with_tool
