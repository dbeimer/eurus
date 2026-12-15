import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from livekit.agents import Agent, AgentSession
from livekit.agents.utils import http_context
from livekit.plugins import openai

from eurus.adapters.audio.local import LocalAudio
from eurus.adapters.livekit.response_audio import set_response_audio


@pytest.mark.asyncio
async def test_realtime_requests_text_only_and_restores_audio_without_replacing_model():
    model = openai.realtime.RealtimeModel(api_key="unused")
    stream = Mock()
    stream._opts = SimpleNamespace(modalities=["audio"])
    model._sessions.add(stream)
    session = AgentSession(llm=model)
    set_response_audio(session, enabled=False)
    assert session.llm is model
    assert model._opts.modalities == ["text"]
    assert stream._opts.modalities == ["text"]
    stream.send_event.assert_called_with(
        {
            "type": "session.update",
            "session": {"type": "realtime", "output_modalities": ["text"]},
        }
    )
    assert not session.output.audio_enabled
    set_response_audio(session, enabled=True)
    assert model._opts.modalities == ["audio"]
    assert stream._opts.modalities == ["audio"]
    stream.send_event.assert_called_with(
        {
            "type": "session.update",
            "session": {"type": "realtime", "output_modalities": ["audio"]},
        }
    )
    assert session.output.audio_enabled
    await session.aclose()


@pytest.mark.asyncio
async def test_real_pipeline_text_reply_does_not_invoke_tts(monkeypatch):
    class TextAgent(Agent):
        async def llm_node(self, chat_ctx, tools, model_settings):
            yield "Respuesta sin audio."

    inference = Mock(side_effect=AssertionError("TTS inference must not be invoked"))
    monkeypatch.setattr(
        "livekit.agents.voice.agent_activity.perform_tts_inference",
        inference,
    )
    speech = openai.TTS(api_key="unused")
    stream = Mock(side_effect=AssertionError("TTS must not be invoked"))
    synthesize = Mock(side_effect=AssertionError("TTS must not be invoked"))
    monkeypatch.setattr(speech, "stream", stream)
    monkeypatch.setattr(speech, "synthesize", synthesize)
    session = AgentSession(llm=openai.LLM(api_key="unused"), tts=speech)
    audio = LocalAudio(session)
    try:
        async with http_context.open():
            await session.start(agent=TextAgent(instructions="Test"))
            audio.suspend()
            set_response_audio(session, enabled=False)
            handle = session.generate_reply(user_input="Hola")
            await asyncio.wait_for(handle, 3)
            assert handle.exception() is None
            assert any(
                item.text_content == "Respuesta sin audio."
                for item in session.history.items
                if item.type == "message"
            )
            inference.assert_not_called()
            stream.assert_not_called()
            synthesize.assert_not_called()
    finally:
        audio.close()
        await session.aclose()
