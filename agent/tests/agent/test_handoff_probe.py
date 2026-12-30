"""Round trip between two voice agents on LiveKit (manifiesto 6.3): the small probe that comes
before any product decision. No models: each agent's `llm_node` is scripted.

What it shows: a tool that returns another `Agent` hands the session over, the second agent
answers from the next turn on with the conversation so far, and the same mechanism brings
the first one back. With an ACP brain the open question stays what each side receives, because
that brain keeps its own conversation (docs/architecture.md); nothing in Eurus uses this yet.
"""

import json

import pytest
from livekit.agents import Agent, AgentSession, function_tool, llm

from eurus.adapters.livekit.factory import create_session

CONFIG = {"pipeline": {"llm_provider": "openai", "llm_model": "unused"}}


def say(text: str) -> llm.ChatChunk:
    return llm.ChatChunk(id="t", delta=llm.ChoiceDelta(role="assistant", content=text))


def call(tool: str) -> llm.ChatChunk:
    calls = [llm.FunctionToolCall(name=tool, arguments=json.dumps({}), call_id=tool)]
    return llm.ChatChunk(id=tool, delta=llm.ChoiceDelta(role="assistant", tool_calls=calls))


class Scripted(Agent):
    script: list = []
    seen: list = []  # what each model step had in its history: (agent, user texts)

    async def llm_node(self, chat_ctx, tools, model_settings):
        users = [m.text_content for m in chat_ctx.items if getattr(m, "role", "") == "user"]
        Scripted.seen.append((type(self).__name__, users))
        for chunk in Scripted.script.pop(0):
            yield chunk


class Eurus(Scripted):
    def __init__(self, chat_ctx=None):
        super().__init__(instructions="You are Eurus.", chat_ctx=chat_ctx)

    @function_tool
    async def to_tutor(self):
        """Hand the conversation to the language tutor."""
        return Tutor(chat_ctx=self.chat_ctx), "handed to the tutor"


class Tutor(Scripted):
    def __init__(self, chat_ctx=None):
        super().__init__(instructions="You are the tutor.", chat_ctx=chat_ctx)

    @function_tool
    async def back_to_eurus(self):
        """Give the conversation back to Eurus."""
        return Eurus(chat_ctx=self.chat_ctx), "back with Eurus"


@pytest.mark.asyncio
async def test_a_second_agent_takes_the_conversation_and_gives_it_back(monkeypatch):
    monkeypatch.setenv("EURUS_OPENAI_API_KEY", "unused")  # built, never called
    Scripted.seen = []
    Scripted.script = [
        [call("to_tutor")],
        [say("Le dejo con el tutor.")],  # the one handing over closes its own turn
        [call("back_to_eurus")],  # the tutor has the next turn
        [say("Back to Eurus you go.")],
    ]
    session: AgentSession = await create_session(CONFIG, "pipeline", interaction="text")
    async with session:
        await session.start(Eurus())
        await session.run(user_input="Quiero practicar inglés")
        assert isinstance(session.current_agent, Tutor)
        await session.run(user_input="That is enough, thank you")
        assert isinstance(session.current_agent, Eurus)
    who = [name for name, _ in Scripted.seen]
    assert who == ["Eurus", "Eurus", "Tutor", "Tutor"]
    # The tutor answers the next turn knowing what was asked before it came in.
    assert Scripted.seen[2][1] == ["Quiero practicar inglés", "That is enough, thank you"]
