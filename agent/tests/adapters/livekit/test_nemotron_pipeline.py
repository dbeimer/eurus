import asyncio
from contextlib import aclosing
from unittest.mock import AsyncMock, Mock

import pytest
from livekit import rtc
from livekit.agents import Agent, stt, vad
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS
from livekit.agents.utils import http_context
from livekit.agents.voice import io

from eurus.adapters.livekit import factory
from eurus.adapters.livekit.deferred_voice import VoiceResources
from eurus.adapters.livekit.session import SessionRuntime
from eurus.application.state import ConversationState


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", [None, "mlx_whisper", "nemotron"])
async def test_selects_stt_preserving_tts_vad_and_closes_failed_acquisitions(monkeypatch, provider):
    speech = Mock(aclose=AsyncMock())
    recognition = Mock(load=AsyncMock(), aclose=AsyncMock())
    selected = Mock(return_value=recognition)
    other = Mock(side_effect=AssertionError("unselected STT"))
    monkeypatch.setattr(factory.openai, "TTS", Mock(return_value=speech))
    monkeypatch.setattr(factory.inference, "VAD", Mock(return_value=Mock(aclose=AsyncMock())))
    is_nemotron = provider == "nemotron"
    for name, target in {
        "mlx_whisper": "mlx_whisper.MlxWhisperSTT",
        "nemotron": "nemotron.LocalNemotronSTT",
    }.items():
        monkeypatch.setattr(
            "eurus.adapters.audio." + target,
            selected if name == (provider or "mlx_whisper") else other,
        )
    pipeline = {"stt_provider": provider} if provider else {}
    components = await factory._load_voice({"pipeline": pipeline})
    assert components[:2] == (recognition, speech)
    selected.assert_called_once_with(**({"manage_server": True} if is_nemotron else {}))
    await factory.close_components(components)
    recognition.aclose.reset_mock()
    speech.aclose.reset_mock()
    recognition.load.side_effect = RuntimeError("unavailable")
    with pytest.raises(RuntimeError, match="unavailable"):
        await factory._load_voice({"pipeline": pipeline})
    speech.aclose.assert_awaited_once()
    recognition.aclose.assert_awaited_once()


class StreamingSTT(stt.STT):
    def __init__(self):
        super().__init__(
            capabilities=stt.STTCapabilities(
                streaming=True, interim_results=True, manual_flush=True, offline_recognize=False
            )
        )
        self.closed = False

    async def _recognize_impl(self, *args, **kwargs):
        raise AssertionError("streaming STT must not use batch")

    def stream(self, *, language=None, conn_options=DEFAULT_API_CONNECT_OPTIONS):
        return StreamingRecognition(stt=self, conn_options=conn_options)

    async def aclose(self):
        self.closed = True


class StreamingRecognition(stt.RecognizeStream):
    async def _run(self):
        dirty = False
        async for frame in self._input_ch:
            final = isinstance(frame, self._FlushSentinel)
            if final and not dirty:
                continue
            self._event_ch.send_nowait(
                stt.SpeechEvent(
                    type=stt.SpeechEventType.FINAL_TRANSCRIPT
                    if final
                    else stt.SpeechEventType.INTERIM_TRANSCRIPT,
                    alternatives=[stt.SpeechData(language="es-ES", text="Hola mundo")],
                )
            )
            dirty = not final


@pytest.mark.asyncio
async def test_deferred_stream_waits_preparation_forwards_flush_and_closes():
    backend = StreamingSTT()
    loader = AsyncMock(return_value=(backend, Mock(aclose=AsyncMock()), Mock(aclose=AsyncMock())))
    resources = VoiceResources(loader, stt_streaming=True)
    stream = resources.stt.stream()
    stream.push_frame(rtc.AudioFrame(b"\0\0" * 1600, 16000, 1, 1600))
    stream.end_input()
    pending = asyncio.create_task(anext(stream))
    await asyncio.sleep(0)
    assert not pending.done()
    loader.assert_not_called()
    await resources.prepare()
    await resources.prepare()
    assert (await pending).type == stt.SpeechEventType.INTERIM_TRANSCRIPT
    assert (await anext(stream)).type == stt.SpeechEventType.FINAL_TRANSCRIPT
    assert [event async for event in stream] == []
    await stream.aclose()
    await resources.aclose()
    loader.assert_awaited_once()
    assert backend.closed


@pytest.mark.asyncio
async def test_close_during_preparation_waits_for_acquisition_and_releases_it():
    started, finish = asyncio.Event(), asyncio.Event()
    backend = StreamingSTT()
    components = (backend, Mock(aclose=AsyncMock()), Mock(aclose=AsyncMock()))

    async def load():
        started.set()
        await finish.wait()
        return components

    resources = VoiceResources(load, stt_streaming=True)
    early_stream = resources.stt.stream()
    preparation = asyncio.create_task(resources.prepare())
    await started.wait()
    preparation.cancel()
    closing = asyncio.create_task(resources.aclose())
    await asyncio.sleep(0)
    assert not closing.done()
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await preparation
    await early_stream.aclose()
    await closing
    assert backend.closed
    assert resources.components is None


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["nemotron"])
async def test_real_session_keeps_streaming_capabilities_and_history_across_modes(
    monkeypatch, provider
):
    monkeypatch.setenv("EURUS_OPENAI_API_KEY", "unused")
    recognition = StreamingSTT()
    components = (recognition, Mock(aclose=AsyncMock()), Mock(aclose=AsyncMock()))
    loader = AsyncMock(return_value=components)
    monkeypatch.setattr(factory, "_load_voice", loader)
    async with http_context.open():
        session = await factory.create_session(
            {"pipeline": {"stt_provider": provider}}, "pipeline", interaction="text"
        )
        state = ConversationState(interaction_mode="text")
        runtime = SessionRuntime(session, state)
        agent = Agent(instructions="test")
        try:
            await runtime.start(agent)
            loader.assert_not_called()
            state.message("user", "retained")
            for mode in ("voice", "text", "voice"):
                assert runtime.interaction.set_mode(mode)
                assert (await runtime.interaction.task).accepted
                assert runtime.session is session
            loader.assert_awaited_once()
            assert ("user", "retained") in state.messages
            assert session._eurus_voice.stt.capabilities.manual_flush

            async def audio():
                yield rtc.AudioFrame(b"\0\0" * 1600, 16000, 1, 1600)

            async with aclosing(agent.stt_node(audio(), {})) as events:
                event = await asyncio.wait_for(anext(events), 2)
                assert event.type == stt.SpeechEventType.INTERIM_TRANSCRIPT
        finally:
            await runtime.aclose()
        assert recognition.closed


class ControlledVAD(vad.VAD):
    def __init__(self):
        super().__init__(capabilities=vad.VADCapabilities(update_interval=0.02))
        self.events = asyncio.Queue()

    def stream(self):
        return ControlledVADStream(self)

    async def aclose(self):
        pass


class ControlledVADStream(vad.VADStream):
    async def _main_task(self):
        while True:
            self._event_ch.send_nowait(await self._vad.events.get())


class QueuedAudio(io.AudioInput):
    def __init__(self):
        super().__init__(label="test input")
        self.frames = asyncio.Queue()

    async def __anext__(self):
        return await self.frames.get()


@pytest.mark.asyncio
async def test_vad_flush_commits_once_and_partials_do_not_start_response(monkeypatch):
    monkeypatch.setenv("EURUS_OPENAI_API_KEY", "unused")
    recognition, detector = StreamingSTT(), ControlledVAD()
    monkeypatch.setattr(
        factory,
        "_load_voice",
        AsyncMock(
            return_value=(recognition, Mock(aclose=AsyncMock(), metrics_metadata={}), detector)
        ),
    )
    responded, partial = asyncio.Event(), asyncio.Event()
    calls = []

    class TestAgent(Agent):
        async def llm_node(self, chat_ctx, tools, model_settings):
            calls.append(chat_ctx.copy())
            responded.set()
            yield "Respuesta de prueba"

        async def tts_node(self, text, model_settings):
            async for _ in text:
                yield rtc.AudioFrame(b"\0\0" * 240, 24000, 1, 240)

    async with http_context.open():
        session = await factory.create_session(
            {"pipeline": {"stt_provider": "nemotron"}}, "pipeline"
        )
        audio = QueuedAudio()
        session.input.audio = audio
        runtime = SessionRuntime(session)
        session.on("user_input_transcribed", lambda e: partial.set() if not e.is_final else None)
        try:
            await runtime.start(TestAgent(instructions="test"))
            for turn in range(2):
                partial.clear()
                responded.clear()
                await detector.events.put(
                    vad.VADEvent(
                        type=vad.VADEventType.START_OF_SPEECH,
                        samples_index=turn * 16000,
                        timestamp=float(turn),
                        speech_duration=0.1,
                        silence_duration=0,
                    )
                )
                await audio.frames.put(rtc.AudioFrame(b"\1\0" * 1600, 16000, 1, 1600))
                await asyncio.wait_for(partial.wait(), 2)
                await asyncio.sleep(0.05)  # A short pause has no VAD end event.
                assert len(calls) == turn
                assert len([m for m in runtime.state.messages if m[0] == "user"]) == turn
                await detector.events.put(
                    vad.VADEvent(
                        type=vad.VADEventType.END_OF_SPEECH,
                        samples_index=(turn + 1) * 16000,
                        timestamp=float(turn + 1),
                        speech_duration=0.5,
                        silence_duration=0.45,
                    )
                )
                await asyncio.wait_for(responded.wait(), 2)
                await asyncio.sleep(0.1)
                assert len(calls) == turn + 1
            users = [text for role, text in runtime.state.messages if role == "user"]
            assert users == ["Hola mundo", "Hola mundo"]
        finally:
            await runtime.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(("llm_provider", "enabled"), [("acp", False), ("openai", True)])
async def test_acp_brain_turns_off_preemptive_replies(monkeypatch, llm_provider, enabled):
    monkeypatch.setenv("EURUS_OPENAI_API_KEY", "unused")
    loader = AsyncMock(return_value=(Mock(aclose=AsyncMock()),) * 3)
    monkeypatch.setattr(factory, "_load_voice", loader)
    async with http_context.open():
        session = await factory.create_session(
            {"pipeline": {"llm_provider": llm_provider}}, "pipeline", interaction="text"
        )
        try:
            assert session.options.preemptive_generation["enabled"] is enabled
        finally:
            await factory.close_components(session._eurus_components)
