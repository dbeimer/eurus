"""SDK facts `add-tool-contexts` relies on (design.md D5-D7), pinned against a real AgentSession.

A tool published mid-turn is not callable until the next model turn; a chained
`generate_reply` after the reply sees it; `update_tools` in `on_user_turn_completed` governs
the reply of that same turn.
"""

import asyncio
from collections import deque

import pytest
from livekit.agents import Agent, AgentSession, function_tool, llm
from livekit.agents.utils import http_context
from livekit.agents.voice.audio_recognition import _EndOfTurnInfo, _EndOfTurnMetrics
from livekit.plugins import openai

from eurus.adapters.livekit.session import SessionRuntime
from eurus.application.state import ConversationState


def call(name: str, call_id: str) -> llm.ChatChunk:
    return llm.ChatChunk(
        id="chunk",
        delta=llm.ChoiceDelta(
            role="assistant",
            tool_calls=[llm.FunctionToolCall(name=name, arguments="{}", call_id=call_id)],
        ),
    )


class ScriptedAgent(Agent):
    """Each model step pops one script entry: a function of the visible tool names that
    returns the chunks to yield. `seen` keeps the names each step saw."""

    def __init__(self, *, late_on_user_turn: bool = False):
        self.late_calls = 0
        self.script: deque = deque()
        self.seen: list[set[str]] = []
        self.late_on_user_turn = late_on_user_turn

        @function_tool()
        async def late_tool() -> str:
            """Appears only after `enable`."""
            self.late_calls += 1
            return "late ok"

        self.late = [late_tool]  # a list: Agent auto-registers bare FunctionTool attributes

        @function_tool()
        async def enable() -> str:
            """Publishes `late_tool` while running."""
            await self.update_tools(list(self.tools) + [late_tool])
            return "enabled"

        super().__init__(instructions="identity", tools=[enable])

    async def on_user_turn_completed(self, turn_ctx, new_message) -> None:
        if self.late_on_user_turn:
            await self.update_tools(list(self.tools) + self.late)

    async def llm_node(self, chat_ctx, tools, model_settings):
        names = set(llm.ToolContext(tools).function_tools)
        self.seen.append(names)
        step = self.script.popleft() if self.script else (lambda _: ["ok"])
        for chunk in step(names):
            yield chunk


def outputs(session) -> list[llm.FunctionCallOutput]:
    return [i for i in session.history.items if i.type == "function_call_output"]


async def wait_for(predicate, timeout=3.0):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.01)


async def run(agent, body):
    session = AgentSession(llm=openai.LLM(api_key="unused"))
    runtime = SessionRuntime(session, ConversationState(interaction_mode="text"))
    try:
        async with http_context.open():
            await runtime.start(agent)
            await body(session)
    finally:
        await runtime.aclose()


async def turn(session, text: str) -> None:
    handle = session.generate_reply(user_input=text)
    await asyncio.wait_for(handle.wait_for_playout(), 3)


@pytest.mark.asyncio
async def test_tool_published_mid_turn_is_callable_only_from_the_next_turn():
    agent = ScriptedAgent()
    agent.script.extend(
        [
            lambda names: [call("enable", "c1")],
            lambda names: [call("late_tool", "c2")],  # same turn: the list is already fixed
            lambda names: ["done"],
            lambda names: [call("late_tool", "c3")],  # next turn: published
            lambda names: ["done"],
        ]
    )

    async def body(session):
        await turn(session, "turn 1")
        assert agent.late_calls == 0
        assert "late_tool" not in agent.seen[1]
        unknown = [o for o in outputs(session) if o.call_id == "c2"]
        assert unknown and unknown[0].is_error
        assert "Unknown function: late_tool" in unknown[0].output
        assert "enable" in unknown[0].output  # the error lists the available tools
        await turn(session, "turn 2")
        assert "late_tool" in agent.seen[-2]
        assert agent.late_calls == 1

    await run(agent, body)


@pytest.mark.asyncio
async def test_chained_reply_after_the_turn_sees_the_new_tool():
    agent = ScriptedAgent()
    agent.script.extend(
        [
            lambda names: [call("enable", "c1")],
            lambda names: ["enabled; one moment"],
            lambda names: [call("late_tool", "c2")] if "late_tool" in names else ["missing"],
            lambda names: ["done"],
        ]
    )

    async def body(session):
        await turn(session, "read this file")
        assert agent.late_calls == 0
        handle = session.generate_reply(instructions="continue the pending request")
        await asyncio.wait_for(handle.wait_for_playout(), 3)
        assert "late_tool" in agent.seen[2]
        assert agent.late_calls == 1

    await run(agent, body)


@pytest.mark.asyncio
async def test_update_tools_in_on_user_turn_completed_governs_that_reply():
    agent = ScriptedAgent(late_on_user_turn=True)
    agent.script.extend(
        [
            lambda names: [call("late_tool", "c1")] if "late_tool" in names else ["missing"],
            lambda names: ["done"],
        ]
    )

    async def body(session):
        # The real end-of-turn path (STT) is the only one that runs on_user_turn_completed.
        info = _EndOfTurnInfo(
            skip_reply=False,
            new_transcript="spoken turn",
            transcript_confidence=1.0,
            metrics=_EndOfTurnMetrics(None, None, None, None),
        )
        assert session._activity.on_end_of_turn(info)
        await wait_for(lambda: agent.late_calls == 1)
        assert "late_tool" in agent.seen[0]

    await run(agent, body)
