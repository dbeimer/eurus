import asyncio

import pytest
from livekit.agents.voice.io import AudioInput

from eurus.adapters.livekit.session import WakeAudioTee


class Frames(AudioInput):
    def __init__(self, count):
        super().__init__(label="fake")
        self.left = iter(range(count))

    async def __anext__(self):
        try:
            return next(self.left)
        except StopIteration:
            raise StopAsyncIteration from None


@pytest.mark.asyncio
async def test_tee_hands_every_frame_on_and_never_blocks_on_a_full_queue():
    queue = asyncio.Queue(2)
    tee = WakeAudioTee(Frames(10), queue)
    delivered = [frame async for frame in tee]  # nobody drains the queue
    assert delivered == list(range(10))
    detector = [queue.get_nowait() for _ in range(queue.qsize())]
    assert detector == [8, 9]  # the oldest frames were dropped, the newest kept


@pytest.mark.asyncio
async def test_sleep_tool_takes_effect_only_after_playout():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from eurus.adapters.livekit.session import SessionRuntime
    from eurus.application.state import ConversationState
    from eurus.application.wake import ASLEEP, AWAKE, WakeState

    callbacks = {}
    session = Mock(start=AsyncMock(), aclose=AsyncMock())
    session.on = lambda name: lambda callback: callbacks.setdefault(name, callback)
    state = ConversationState()
    runtime = SessionRuntime(session, state)
    try:
        await runtime.start(Mock())
        runtime.wake = wake = WakeState()
        wake.set_awake(True)
        state.sleep_requested = True
        for busy in ("thinking", "speaking"):
            callbacks["agent_state_changed"](SimpleNamespace(new_state=busy))
        assert wake.state == AWAKE
        callbacks["agent_state_changed"](SimpleNamespace(new_state="listening"))
        assert wake.state == ASLEEP and not state.sleep_requested
    finally:
        await runtime.aclose()


def test_asleep_preemptive_generation_only_for_phrases_naming_eurus(monkeypatch):
    from types import SimpleNamespace

    from livekit.agents.voice.agent_activity import AgentActivity

    from eurus.adapters.livekit.session import gate_preemptive_generation
    from eurus.application.wake import WakeState

    started = []
    monkeypatch.setattr(
        AgentActivity, "on_preemptive_generation", lambda self, info: started.append(info)
    )
    gate_preemptive_generation()
    gate_preemptive_generation()  # idempotent: one wrapper
    wake = WakeState(acoustic=False)
    activity = SimpleNamespace(_agent=SimpleNamespace(wake=wake))

    def say(text):
        return AgentActivity.on_preemptive_generation(
            activity, SimpleNamespace(new_transcript=text)
        )

    say("¿a qué hora cenamos?")
    say("oye Eurus, ¿qué hora es?")
    wake.set_awake(True)
    say("¿a qué hora cenamos?")
    activity._agent.wake = None  # no asleep state: as LiveKit does
    say("hola")
    assert [i.new_transcript for i in started] == [
        "oye Eurus, ¿qué hora es?",
        "¿a qué hora cenamos?",
        "hola",
    ]
