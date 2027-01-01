"""Guests (docs/guests.md): Eurus hands the conversation to another agent and gets it back.
No models: each agent's `llm_node` is scripted, as in test_handoff_probe.py."""

import json

import pytest
from livekit.agents import llm

from eurus.agent.agent import EurusVoiceAgent
from eurus.agent.guest import GUEST_NOTE, GuestAgent
from eurus.agent.prompts import build_instructions

CONFIG = {"pipeline": {"llm_provider": "openai", "llm_model": "unused"}}
GUESTS = {
    "tutor": {
        "description": "English tutor for conversation practice.",
        "instructions": "You are an English tutor.",
        "llm": {"provider": "openai"},
        "share_turns": 2,
    }
}
SCRIPT: list = []
SEEN: list = []  # what each model step had: (agent, instructions, [(role, text)])


def say(text: str) -> llm.ChatChunk:
    return llm.ChatChunk(id="t", delta=llm.ChoiceDelta(role="assistant", content=text))


def call(tool: str, **arguments) -> llm.ChatChunk:
    calls = [llm.FunctionToolCall(name=tool, arguments=json.dumps(arguments), call_id=tool)]
    return llm.ChatChunk(id=tool, delta=llm.ChoiceDelta(role="assistant", tool_calls=calls))


async def scripted(self, chat_ctx, tools, model_settings):
    said = [(m.role, m.text_content) for m in chat_ctx.items if m.type == "message"]
    system = "".join(text for role, text in said if role == "system")
    SEEN.append((type(self).__name__, system, [s for s in said if s[0] != "system"]))
    for chunk in SCRIPT.pop(0):
        yield chunk


@pytest.mark.asyncio
async def test_eurus_hands_over_to_a_guest_and_gets_the_conversation_back(monkeypatch, start_agent):
    monkeypatch.setenv("EURUS_OPENAI_API_KEY", "unused")  # built, never called
    monkeypatch.setattr(EurusVoiceAgent, "llm_node", scripted)
    monkeypatch.setattr(GuestAgent, "llm_node", scripted)
    SEEN.clear()
    SCRIPT[:] = [
        [say("Hola.")],
        [call("hand_over", guest="tutor", reason="practise English")],
        [say("Le dejo con el tutor.")],  # the one handing over closes its own turn
        [say("Sure, let's talk.")],
        [call("back_to_eurus", summary="Practised greetings for a while.")],
        [say("Bye!")],
        [say("Aquí estoy.")],
    ]
    eurus = EurusVoiceAgent(guests=GUESTS)
    assert "`tutor`: English tutor" in eurus.instructions
    async with start_agent(eurus, CONFIG) as session:
        await session.run(user_input="Hola Eurus")
        await session.run(user_input="Quiero practicar inglés")
        guest = session.current_agent
        assert isinstance(guest, GuestAgent)
        await session.run(user_input="How are you?")
        await session.run(user_input="That is enough, thank you")
        assert session.current_agent is eurus  # the same instance, with its own history
        await session.run(user_input="¿Sigues ahí?")
    assert [who for who, _, _ in SEEN] == ["EurusVoiceAgent"] * 3 + ["GuestAgent"] * 3 + [
        "EurusVoiceAgent"
    ]
    _, system, heard = SEEN[3]  # the guest's first step: its instructions and the shared turns
    assert "You are an English tutor." in system and GUEST_NOTE in system
    assert "practise English" in system
    assert heard == [  # `share_turns: 2` of Eurus's conversation, then the new turn
        ("assistant", "Hola."),
        ("user", "Quiero practicar inglés"),
        ("user", "How are you?"),
    ]
    back = [text for _, text in SEEN[6][2]]
    assert "[guest `tutor` handed back: Practised greetings for a while.]" in back
    assert "How are you?" not in back  # what was said with the guest stays with the guest


def test_without_guests_there_is_no_tool_and_the_prompt_does_not_change(isolated):
    plain = EurusVoiceAgent()
    assert "hand_over" not in {t.id for t in plain.tools}
    assert "hand_over" not in plain.instructions and "## Guests" not in plain.instructions
    with_guests = EurusVoiceAgent(guests=GUESTS)
    assert "hand_over" in {t.id for t in with_guests.tools}
    assert build_instructions(guests=GUESTS, tool_names={"memory"}) == build_instructions(
        tool_names={"memory"}
    )  # the guidance follows the tool, not the setting alone


@pytest.mark.asyncio
async def test_an_unknown_guest_or_a_model_that_cannot_be_built_keeps_eurus(isolated):
    from eurus.agent.agent import _hand_over_tool

    eurus = EurusVoiceAgent(guests=GUESTS)
    hand_over = _hand_over_tool(eurus)
    assert (await hand_over(None, "cook", "x")).startswith("error unknown-guest: valid: tutor")

    async def broken(name, options):
        raise KeyError("EURUS_ANTHROPIC_API_KEY")

    eurus.guest_llm = broken
    assert (await hand_over(None, "tutor", "x")).startswith("error guest-unavailable")
