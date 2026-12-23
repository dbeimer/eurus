"""Windows stay out of the turns; WINDOWS_GUIDANCE points to client_window_list."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from eurus.agent.agent import EurusVoiceAgent
from eurus.agent.guidance import WINDOWS_GUIDANCE
from eurus.agent.prompts import build_instructions
from eurus.agent.windows import WindowType
from eurus.bootstrap import worker

PDF = {
    "id": "content-1",
    "type": "pdf",
    "title": "a.pdf",
    "actions": ["close"],
    "pinned": False,
    "maximized": False,
}


def snapshot(rev, *windows, active=None):
    return {"v": 1, "epoch": "e", "rev": rev, "active": active, "windows": list(windows)}


@pytest.mark.asyncio
async def test_turns_never_carry_the_windows():
    agent = EurusVoiceAgent()
    agent.windows.declare("d", {"pdf": WindowType("pdf", "PDF", "pdf")})
    agent.windows.apply("d", snapshot(1, PDF, active="content-1"))
    message = SimpleNamespace(text_content="¿qué tengo abierto?", content=["¿qué tengo abierto?"])
    await agent.on_user_turn_completed(None, message)
    assert message.content == ["¿qué tengo abierto?"]  # client_window_list when needed
    session = SimpleNamespace(interrupt=AsyncMock(), generate_reply=Mock())
    runtime = SimpleNamespace(
        agent=agent, session=session, state=SimpleNamespace(interaction_mode="voice")
    )
    await worker._on_text(runtime, "¿y ahora?")
    assert session.generate_reply.call_args.kwargs["user_input"] == "¿y ahora?"


@pytest.mark.asyncio
async def test_window_guidance_only_with_window_types():
    tools = {"get_time"}
    assert build_instructions(tool_names=tools) == build_instructions(
        tool_names=tools, windows=False
    )
    assert WINDOWS_GUIDANCE in build_instructions(tool_names=tools, windows=True)


@pytest.mark.asyncio
async def test_opening_or_closing_a_window_leaves_the_instructions_alone():
    agent = EurusVoiceAgent()
    agent.prompt_flags["windows"] = True
    agent.windows.declare("d", {"content": WindowType("content", "contenido")})
    await agent.rebuild()
    before = agent.instructions
    window = PDF | {"type": "content"}
    agent.windows.apply("d", snapshot(1, window, active="content-1"))
    await agent.rebuild()
    agent.windows.apply("d", snapshot(2))
    await agent.rebuild()
    assert agent.instructions == before


@pytest.mark.asyncio
async def test_dictation_transcribes_without_answering():
    from livekit.agents import StopResponse

    registered = {}
    agent = EurusVoiceAgent()
    participant = SimpleNamespace(register_rpc_method=lambda n, fn: registered.__setitem__(n, fn))
    worker._register_rpc(participant, SimpleNamespace(agent=agent))
    await registered["setDictation"](
        SimpleNamespace(payload='{"active": true}', caller_identity="app")
    )
    with pytest.raises(StopResponse):
        await agent.on_user_turn_completed(None, SimpleNamespace(text_content="hola"))
    await registered["setDictation"](
        SimpleNamespace(payload='{"active": false}', caller_identity="app")
    )
    message = SimpleNamespace(text_content="hola", content=["hola"])
    await agent.on_user_turn_completed(None, message)
    assert message.content == ["hola"]
