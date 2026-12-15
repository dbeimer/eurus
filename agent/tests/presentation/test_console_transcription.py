import asyncio
from io import StringIO
from unittest.mock import AsyncMock, Mock

import pytest
from livekit.agents import Agent, AgentSession
from livekit.agents.utils import http_context
from livekit.plugins import openai
from rich.console import Console

from eurus.adapters.livekit.session import SessionRuntime
from eurus.application.state import ConversationState
from eurus.presentation.console.transcription import ConsoleTextOutput
from eurus.presentation.console.view import ConsoleView


@pytest.mark.asyncio
@pytest.mark.parametrize("interrupted", [False, True])
async def test_real_session_displays_deltas_before_completion_without_duplicate_message(
    interrupted,
):
    release = asyncio.Event()
    first = asyncio.Event()

    class TextAgent(Agent):
        async def llm_node(self, chat_ctx, tools, model_settings):
            yield "Hola "
            first.set()
            await release.wait()
            yield "mundo."

    state = ConversationState(interaction_mode="text")
    session = AgentSession(llm=openai.LLM(api_key="unused"))
    session.output.transcription = ConsoleTextOutput(state)
    runtime = SessionRuntime(session, state)
    try:
        async with http_context.open():
            await runtime.start(TextAgent(instructions="test"))
            assert runtime.interaction.submit("saluda")
            await asyncio.wait_for(first.wait(), 3)
            async with asyncio.timeout(3):
                while state.assistant_partial != "Hola ":
                    await asyncio.sleep(0.01)
            assert not runtime.interaction.reply_task.done()
            assert not any(role == "assistant" for role, _ in state.messages)
            if interrupted:
                assert await runtime.interaction.interrupt()
            else:
                release.set()
            await asyncio.wait_for(runtime.interaction.reply_task, 3)
            assistants = [text for role, text in state.messages if role == "assistant"]
            assert assistants == (["Hola "] if interrupted else ["Hola mundo."])
            assert not state.assistant_partial
    finally:
        release.set()
        await runtime.aclose()


@pytest.mark.asyncio
async def test_sink_preserves_chain_and_discards_old_conversation_deltas():
    state = ConversationState()
    downstream = Mock(capture_text=AsyncMock())
    sink = ConsoleTextOutput(state, downstream)
    await sink.capture_text("Anterior")
    state.clear_conversation()
    await sink.capture_text(" tardío")
    assert not state.assistant_partial
    sink.flush()
    await sink.capture_text("Nuevo")
    assert state.assistant_partial == "Nuevo"
    state.message("assistant", "Nuevo")
    assert not state.assistant_partial
    assert downstream.capture_text.await_count == 3
    downstream.flush.assert_called_once()


@pytest.mark.parametrize("mode", ["voice", "text"])
def test_partial_assistant_is_rendered_once_and_as_literal_text(mode):
    state = ConversationState(interaction_mode=mode, assistant_partial="Hola [red]mundo[/red]")
    view = ConsoleView(state)
    output = StringIO()
    Console(file=output, width=110, height=30).print(view.render(110, 30))
    assert output.getvalue().count("Hola [red]mundo[/red]") == 1
