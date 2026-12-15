import inspect

import pytest
from livekit.agents.llm import ToolContext

from eurus.agent.agent import EurusVoiceAgent
from eurus.agent.prompts import build_instructions
from eurus.application.state import ConversationState


def test_reset_guidance_in_prompt():
    prompt = build_instructions()
    assert "## New conversation" in prompt and "only after they confirm" in prompt


@pytest.mark.asyncio
async def test_new_conversation_tool_has_no_args_and_only_marks_the_request():
    agent = EurusVoiceAgent()
    assert "new_conversation" in ToolContext(agent.tools).function_tools
    assert list(inspect.signature(agent.new_conversation).parameters) == ["context"]
    assert await agent.new_conversation(None) == "unavailable"  # no session wired
    agent.conversation = state = ConversationState()
    state.messages.append(("user", "hola"))
    assert "ok" in await agent.new_conversation(None)
    assert state.reset_requested and list(state.messages) == [("user", "hola")]


@pytest.mark.asyncio
async def test_only_tools_narrows_what_the_model_sees_and_its_guidance():
    full = EurusVoiceAgent()
    small = EurusVoiceAgent(only_tools=["get_time", "memory"])
    assert {t.id for t in small.tools} <= {"get_time", "memory"}
    assert "memory" in {t.id for t in small.tools}
    assert set(small.published()) <= {"get_time", "memory"}
    assert len(small.instructions) < len(full.instructions)  # conditional guidance goes too


def test_only_tools_gives_the_training_prompt_blocks(monkeypatch, tmp_path):
    from eurus.agent import prompts

    (tmp_path / "USER.md").write_text("# USER\n- Se llama Ana\n")
    monkeypatch.setattr(prompts, "MEMORY_DIR", tmp_path)
    _, blocks = prompts.build_prompt(tool_names={"memory"}, tts_provider="elevenlabs", compact=True)
    assert {b.name for b in blocks} <= prompts.TRAINED_BLOCKS
    _, full = prompts.build_prompt(tool_names={"memory"}, tts_provider="elevenlabs")
    assert {"USER", "ELEVENLABS"} <= {b.name for b in full}
