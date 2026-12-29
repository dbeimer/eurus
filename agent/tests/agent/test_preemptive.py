"""Preemptive reply: turns reach the LLM as the user said them; dropped turns never call it."""

from unittest.mock import AsyncMock

import pytest
from livekit.agents import Agent, llm

from eurus.agent.agent import EurusVoiceAgent
from eurus.application.state import ConversationState
from eurus.application.wake import WakeState


def voice(text):
    return llm.ChatMessage(role="user", content=[text], transcript_confidence=0.9)


@pytest.fixture
def seen(monkeypatch):
    calls = []

    async def fake(agent, chat_ctx, tools, settings):
        calls.append(chat_ctx.items[-1].content)
        yield "ok"

    monkeypatch.setattr(Agent.default, "llm_node", fake)
    return calls


@pytest.fixture
def agent():
    agent = EurusVoiceAgent()
    agent.conversation = ConversationState()
    agent.enable_wake(WakeState(acoustic=False))
    agent.acp = AsyncMock()
    agent.acp.route_turn.side_effect = lambda text: text
    agent.acp.live_state = lambda: ""  # nothing open
    return agent


async def run(agent, msg):
    ctx = llm.ChatContext([msg])
    return [c async for c in agent.llm_node(ctx, [], None)]


@pytest.mark.asyncio
async def test_preemptive_call_carries_only_what_the_user_said(agent, seen):
    agent.wake.set_awake(True)
    early = voice("Eurus")
    assert await run(agent, early) == ["ok"]
    assert seen[-1] == ["Eurus"]
    final = voice("Eurus")
    await agent.on_user_turn_completed(None, final)
    assert final.content == ["Eurus"]
    assert agent.preflight_lead is not None  # the adopted preemptive reply is measured


@pytest.mark.asyncio
async def test_asleep_unnamed_or_dictation_never_reaches_the_llm(agent, seen):
    assert await run(agent, voice("pásame la sal")) == []
    agent.wake.set_awake(True)
    agent.dictation = True
    assert await run(agent, voice("hola")) == []
    assert seen == []


@pytest.mark.asyncio
async def test_typed_turns_are_left_alone(agent, seen):
    await run(agent, llm.ChatMessage(role="user", content=["Eurus"]))
    assert seen[-1] == ["Eurus"]


@pytest.mark.asyncio
async def test_no_user_turn_carries_anything_added(agent, monkeypatch):
    sent = []

    async def fake(agent, chat_ctx, tools, settings):
        sent.append([m.content for m in chat_ctx.items])
        yield "ok"

    monkeypatch.setattr(Agent.default, "llm_node", fake)
    agent.wake.set_awake(True)
    old, new = voice("Eurus"), voice("Eurus")
    await agent.on_user_turn_completed(None, new)
    ctx = llm.ChatContext([old, llm.ChatMessage(role="assistant", content=["Diga."]), new])
    [c async for c in agent.llm_node(ctx, [], None)]
    assert old.content == new.content == ["Eurus"]  # history untouched
    assert sent[-1] == [["Eurus"], ["Diga."], ["Eurus"]]
