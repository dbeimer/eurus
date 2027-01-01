"""The hand-over to a guest and back, through a real LiveKit room (docs/guests.md).

The user is a second participant: its turns travel as LiveKit text and the answers come back
as the room's transcription, as with the desktop app when typing. No voice models are loaded
and each agent's `llm_node` is scripted; what is real is the room, the session and the agents.
It needs a LiveKit server of its own, never the one Eurus is using:

    livekit-server --config <a config on other ports> &
    EURUS_PROBE_URL=ws://127.0.0.1:7980 EURUS_PROBE_KEY=devkey EURUS_PROBE_SECRET=<secret> \\
        uv run --no-sync python -m pytest evals/test_guest_room.py -v -s
"""

import asyncio
import os

import pytest
from livekit import api, rtc
from livekit.agents import room_io

from eurus.adapters.livekit.factory import create_session
from eurus.agent.agent import EurusVoiceAgent
from eurus.agent.guest import GuestAgent
from tests.agent import test_guests as G

URL = os.getenv("EURUS_PROBE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="needs a LiveKit server of its own")


def token(identity: str) -> str:
    grant = api.VideoGrants(room_join=True, room="guest-probe")
    key, secret = os.environ["EURUS_PROBE_KEY"], os.environ["EURUS_PROBE_SECRET"]
    return api.AccessToken(key, secret).with_identity(identity).with_grants(grant).to_jwt()


@pytest.mark.asyncio
async def test_the_hand_over_and_the_return_travel_through_a_room(isolated, monkeypatch):
    monkeypatch.setenv("EURUS_OPENAI_API_KEY", "unused")  # built, never called
    monkeypatch.setattr(EurusVoiceAgent, "llm_node", G.scripted)
    monkeypatch.setattr(GuestAgent, "llm_node", G.scripted)
    G.SEEN.clear()
    G.SCRIPT[:] = [
        [G.call("hand_over", guest="tutor", reason="practise English")],
        [G.say("Le dejo con el tutor.")],
        [G.say("Sure, let's talk.")],
        [G.call("back_to_eurus", summary="Practised greetings.")],
        [G.say("Bye!")],
        [G.say("Aquí estoy.")],
    ]
    agent_room, user_room = rtc.Room(), rtc.Room()
    heard: list[str] = []

    async def read(reader: rtc.TextStreamReader) -> None:
        text = await reader.read_all()
        if text.strip():
            heard.append(text)

    def on_text(reader: rtc.TextStreamReader, who: str) -> None:
        asyncio.ensure_future(read(reader))

    user_room.register_text_stream_handler("lk.transcription", on_text)
    await user_room.connect(URL, token("user"))  # first: the session links who is already in
    await agent_room.connect(URL, token("eurus"))
    eurus = EurusVoiceAgent(guests=G.GUESTS)
    session = await create_session(G.CONFIG, "pipeline", interaction="text")

    async def turn(text: str, expected: str) -> None:
        await user_room.local_participant.send_text(text, topic="lk.chat")
        for _ in range(100):
            if any(expected in line for line in heard):
                return
            await asyncio.sleep(0.1)
        raise AssertionError(f"{expected!r} never reached the user: {heard}")

    try:
        await session.start(
            eurus,
            room=agent_room,
            room_options=room_io.RoomOptions(
                audio_input=False, audio_output=False, participant_identity="user"
            ),
        )
        await asyncio.sleep(1)  # the session links the user
        await turn("Quiero practicar inglés", "Le dejo con el tutor.")
        assert isinstance(session.current_agent, GuestAgent)
        await turn("How are you?", "Sure, let's talk.")
        await turn("That is enough, thank you", "Bye!")
        assert session.current_agent is eurus
        await turn("¿Sigues ahí?", "Aquí estoy.")
    finally:
        await session.aclose()
        await user_room.disconnect()
        await agent_room.disconnect()
    assert [who for who, _, _ in G.SEEN] == ["EurusVoiceAgent"] * 2 + ["GuestAgent"] * 3 + [
        "EurusVoiceAgent"
    ]
    print(f"\n  heard through the room: {heard}")
