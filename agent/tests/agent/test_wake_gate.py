from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from livekit.agents import StopResponse, llm
from livekit.agents.llm import ToolContext

from eurus.adapters.livekit.stt_backlog import BacklogSTT
from eurus.agent.agent import EurusVoiceAgent
from eurus.agent.prompts import build_instructions
from eurus.application.state import ConversationState
from eurus.application.wake import AWAKE, WakeState
from eurus.bootstrap.worker import _end_dictation


def turn(text):
    return llm.ChatMessage(role="user", content=[text])


@pytest.fixture
def agent():
    agent = EurusVoiceAgent()
    agent.conversation = ConversationState()
    agent.enable_wake(WakeState(aliases=["euros"]))
    agent.acp = AsyncMock()
    agent.acp.route_turn.side_effect = lambda text: text
    return agent


@pytest.mark.asyncio
async def test_asleep_drops_the_turn_without_reaching_the_bridge(agent):
    with pytest.raises(StopResponse):
        await agent.on_user_turn_completed(None, turn("añade tests al módulo de pagos"))
    agent.acp.route_turn.assert_not_called()


@pytest.mark.asyncio
async def test_awake_in_bridge_routes_as_today(agent):
    agent.wake.set_awake(True)
    agent.acp.route_turn.side_effect = lambda text: None  # the agent takes it
    with pytest.raises(StopResponse):
        await agent.on_user_turn_completed(None, turn("añade tests al módulo de pagos"))
    agent.acp.route_turn.assert_awaited_once_with("añade tests al módulo de pagos")


@pytest.mark.asyncio
async def test_waking_turn_is_for_eurus_even_in_bridge(agent):
    agent.wake.detected()
    message = turn("¿cómo va el agente, Eurus?")
    await agent.on_user_turn_completed(None, message)
    assert agent.wake.state == AWAKE
    agent.acp.route_turn.assert_not_called()
    assert message.content == ["¿cómo va el agente, Eurus?"]


@pytest.mark.asyncio
async def test_stay_silent_raises_stop_response_and_keeps_awake(agent):
    agent.wake.set_awake(True)
    tool = ToolContext(agent.base_tools).function_tools["stay_silent"]
    with pytest.raises(StopResponse):  # the SDK turns it into a silent output: no reply, no audio
        await tool(None)
    assert agent.wake.state == AWAKE


@pytest.mark.asyncio
async def test_sleep_tool_only_marks_the_request(agent):
    agent.wake.set_awake(True)
    tool = ToolContext(agent.base_tools).function_tools["sleep"]
    assert "ok" in await tool(None)
    assert agent.conversation.sleep_requested and agent.wake.state == AWAKE


def test_wake_tools_and_guidance_exist_only_with_the_detector():
    plain = EurusVoiceAgent()
    names = set(ToolContext(plain.base_tools).function_tools)
    assert not names & {"sleep", "stay_silent"}
    plain.enable_wake(WakeState())
    assert {"sleep", "stay_silent"} <= set(ToolContext(plain.base_tools).function_tools)
    assert "## Listening" not in build_instructions(tool_names=names)
    assert "## Listening" in build_instructions(tool_names=names | {"sleep"})


@pytest.mark.asyncio
async def test_asleep_named_turn_asks_the_classifier(agent):
    agent.wake.acoustic = False
    agent.wake.classify = AsyncMock(return_value=False)
    with pytest.raises(StopResponse):
        await agent.on_user_turn_completed(None, turn("Eurus es muy lento"))
    agent.wake.classify.assert_awaited_once_with("Eurus es muy lento")
    with pytest.raises(StopResponse):  # no name: dropped without asking
        await agent.on_user_turn_completed(None, turn("¿a qué hora cenamos?"))
    agent.wake.classify.assert_awaited_once()
    agent.wake.classify.return_value = None  # classifier failed: the rule decides
    await agent.on_user_turn_completed(None, turn("Eurus, ¿qué hora es?"))
    assert agent.wake.awake


@pytest.mark.asyncio
async def test_name_alone_wakes_without_the_classifier(agent):
    agent.wake.acoustic = False
    agent.wake.classify = AsyncMock(return_value=False)
    await agent.on_user_turn_completed(None, turn("¡Eurus!"))
    assert agent.wake.awake
    agent.wake.classify.assert_not_awaited()


@pytest.mark.asyncio
async def test_each_turn_reports_whether_the_model_heard_it(agent):
    heard = []
    agent.on_turn = heard.append
    with pytest.raises(StopResponse):
        await agent.on_user_turn_completed(None, turn("hablo con otra persona"))
    agent.wake.set_awake(True)
    await agent.on_user_turn_completed(None, turn("¿qué hora es?"))
    agent.dictation = True
    with pytest.raises(StopResponse):
        await agent.on_user_turn_completed(None, turn("texto dictado"))
    assert heard == [False, True, False]


@pytest.fixture
def dictating(agent, monkeypatch):
    """Awake, dictating, with the batch STT that knows which phrases were dictated."""
    stt = BacklogSTT(stt=MagicMock(), vad=None)
    session = SimpleNamespace(stt=stt)
    monkeypatch.setattr(EurusVoiceAgent, "session", property(lambda self: session))
    agent.wake.set_awake(True)
    agent.dictation, agent.dictation_by = True, "app"
    return SimpleNamespace(agent=agent, session=session, stt=stt)


@pytest.mark.asyncio
async def test_a_turn_with_only_dictation_is_dropped_after_the_end(dictating):
    dictating.stt.sent("compra pan ", False)
    _end_dictation(dictating)
    dictating.stt.sent("y leche.", True)  # it was still being transcribed at the cut
    with pytest.raises(StopResponse):
        await dictating.agent.on_user_turn_completed(None, turn("compra pan  y leche."))


@pytest.mark.asyncio
async def test_dictation_and_order_in_one_turn_leave_only_the_order(dictating):
    dictating.stt.sent("compra pan.", False)
    _end_dictation(dictating)
    dictating.stt.sent("¿Qué hora es?", False)
    message = turn("compra pan. ¿Qué hora es?")
    assert dictating.agent._without_dictation(message, consume=False) == "¿Qué hora es?"
    await dictating.agent.on_user_turn_completed(None, message)
    assert message.content == ["¿Qué hora es?"]


@pytest.mark.asyncio
async def test_a_turn_after_the_dictation_is_heard_whole(dictating):
    dictating.stt.sent("compra pan.", False)
    with pytest.raises(StopResponse):
        await dictating.agent.on_user_turn_completed(None, turn("compra pan."))
    _end_dictation(dictating)
    dictating.stt.sent("compra pan.", False)  # the same words, now for Eurus
    message = turn("compra pan.")
    await dictating.agent.on_user_turn_completed(None, message)
    assert message.content == ["compra pan."]


@pytest.mark.asyncio
async def test_a_streaming_stt_drops_the_turn_begun_before_the_end(dictating):
    dictating.session.stt = object()
    _end_dictation(dictating)
    end = dictating.agent.dictation_end
    before, after = turn("compra pan"), turn("¿qué hora es?")
    before.metrics = {"started_speaking_at": end - 1}
    after.metrics = {"started_speaking_at": end + 1}
    with pytest.raises(StopResponse):
        await dictating.agent.on_user_turn_completed(None, before)
    await dictating.agent.on_user_turn_completed(None, after)
    _end_dictation(dictating)  # already off: the client's `false` on connect changes nothing
    assert dictating.agent.dictation_end == end


def test_notices_wait_for_the_dictation_and_go_when_it_ends():
    from eurus.adapters.livekit.proactive import LiveKitVoice

    runtime = SimpleNamespace(
        agent=SimpleNamespace(dictation=True, dictation_by="app"),
        session=SimpleNamespace(current_speech=None, agent_state="listening", user_state="away"),
        stopped=MagicMock(is_set=lambda: False),
        proactive=MagicMock(),
    )
    assert not LiveKitVoice(runtime).is_safe()
    _end_dictation(runtime)
    assert LiveKitVoice(runtime).is_safe()
    runtime.proactive.poke.assert_called_once()
