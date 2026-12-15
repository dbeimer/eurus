"""Finished-turn notices against a real AgentSession in text mode with a scripted LLM."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import pytest_asyncio
from livekit.agents import Agent, AgentSession
from livekit.agents.utils import http_context
from livekit.plugins import openai

from eurus.adapters.livekit.acp_rpc import AcpVoice
from eurus.adapters.livekit.session import SessionRuntime
from eurus.agent.contexts import ContextRegistry
from eurus.application import proactive
from eurus.application.state import ConversationState

NOTICE_MARK = "from the code agents you delegated to"


class ScriptedAgent(Agent):
    """User turns answer "reply to: <text>"; notice turns answer "notice" once `gate` opens."""

    def __init__(self):
        super().__init__(instructions="identity")
        self.gate = asyncio.Event()
        self.gate.set()
        self.hold_user = asyncio.Event()
        self.hold_user.set()
        self.registry = ContextRegistry()  # AcpVoice activates `code` on every notice

    async def rebuild(self):
        pass

    async def llm_node(self, chat_ctx, tools, model_settings):
        items = [i for i in chat_ctx.items if i.type == "message"]
        last = items[-1]
        if last.role == "system" and NOTICE_MARK in last.text_content:
            await self.gate.wait()
            yield "notice"
        else:
            await self.hold_user.wait()
            yield f"reply to: {last.text_content}"


def assistant_texts(session):
    return [
        i.text_content
        for i in session.history.items
        if i.type == "message" and i.role == "assistant"
    ]


async def wait_for(predicate, timeout=3.0):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.01)


@pytest_asyncio.fixture
async def stack(monkeypatch):
    monkeypatch.setattr(proactive, "GRACE", 0.1)
    state = ConversationState(interaction_mode="text")
    session = AgentSession(llm=openai.LLM(api_key="unused"))
    runtime = SessionRuntime(session, state)
    agent = ScriptedAgent()
    async with http_context.open():
        await runtime.start(agent)
        room = SimpleNamespace(
            local_participant=SimpleNamespace(perform_rpc=AsyncMock(return_value="{}")),
            remote_participants={},
        )
        voice = AcpVoice(room, runtime)
        voice.register(SimpleNamespace(register_rpc_method=Mock()))
        try:
            yield session, agent, voice
        finally:
            await runtime.aclose()


def notice(turn):
    return SimpleNamespace(
        payload=json.dumps({"session": "acp", "turnId": turn, "response": f"result {turn}"})
    )


@pytest.mark.asyncio
async def test_notice_arriving_mid_turn_is_spoken_after_the_user_reply(stack):
    session, agent, voice = stack
    agent.hold_user.clear()
    session.generate_reply(user_input="hola")
    await wait_for(lambda: session.agent_state != "listening")
    await voice.acp_response(notice("t1"))
    await asyncio.sleep(0.2)
    assert assistant_texts(session) == []  # nothing spoken while the user turn is open
    agent.hold_user.set()
    await wait_for(lambda: voice.notices == {})
    assert assistant_texts(session) == ["reply to: hola", "notice"]


@pytest.mark.asyncio
async def test_user_turn_during_grace_goes_first(stack):
    session, agent, voice = stack
    await voice.acp_response(notice("t1"))
    await asyncio.sleep(0.02)  # inside the grace window
    session.generate_reply(user_input="espera")
    await wait_for(lambda: voice.notices == {})
    assert assistant_texts(session) == ["reply to: espera", "notice"]


@pytest.mark.asyncio
async def test_forced_interrupt_returns_notice_to_mailbox(stack):
    session, agent, voice = stack
    agent.gate.clear()
    await voice.acp_response(notice("t1"))
    await wait_for(lambda: session.current_speech is not None)
    await session.interrupt(force=True)
    await wait_for(lambda: voice._drain_task.done())
    pending = voice.notices[("acp", "t1")]
    assert pending.stage == "received" and pending.attempts == 1
    assert assistant_texts(session) == []
    agent.gate.set()
    await wait_for(lambda: session.agent_state == "listening")
    voice._on_state(SimpleNamespace(new_state="listening"))
    await wait_for(lambda: voice.notices == {})
    assert assistant_texts(session) == ["notice"]
