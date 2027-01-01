import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from eurus.adapters.livekit import factory as voice_session


@pytest.mark.asyncio
async def test_pipeline_uses_local_stt_and_preserves_configurable_cloud_components(monkeypatch):
    whisper = SimpleNamespace(load=AsyncMock())
    constructor = Mock(return_value=whisper)
    monkeypatch.setattr("eurus.adapters.audio.mlx_whisper.MlxWhisperSTT", constructor)
    vad, eot = Mock(), Mock()
    monkeypatch.setattr(voice_session.inference, "VAD", vad)
    monkeypatch.setattr(voice_session.inference, "TurnDetector", eot)
    session = Mock()
    monkeypatch.setattr(voice_session, "AgentSession", session)
    llm, realtime = Mock(), Mock()
    monkeypatch.setattr(voice_session.openai, "LLM", llm)
    monkeypatch.setattr(voice_session, "load_tts", AsyncMock())
    monkeypatch.setattr(voice_session.openai.realtime, "RealtimeModel", realtime)
    await voice_session.create_session(
        {
            "voice": {"mode": "realtime"},
            "pipeline": {"mlx_whisper": {"model": "small"}, "llm_model": "custom-model"},
        },
        "pipeline",
    )
    constructor.assert_called_once_with(model="small")
    whisper.load.assert_awaited_once()
    llm.assert_called_once_with(model="custom-model", api_key=None)
    assert session.call_args.kwargs["stt"] is whisper
    assert session.call_args.kwargs["turn_handling"]["turn_detection"] is eot.return_value
    eot.assert_called_once_with(version="v1-mini")
    realtime.assert_not_called()
    vad.assert_called_once_with(
        activation_threshold=0.7,
        min_speech_duration=0.18,
        min_silence_duration=0.45,
        prefix_padding_duration=0.5,
    )
    assert session.call_args.kwargs["vad"] is vad.return_value
    assert session.call_args.kwargs["turn_handling"]["interruption"] == {
        "mode": "vad",
        "min_duration": 0.8,
        "min_words": 0,
    }
    assert "endpointing" not in session.call_args.kwargs["turn_handling"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "llm, expected",
    [({}, "gpt-realtime-2.1"), ({"model": "custom-realtime"}, "custom-realtime")],
)
async def test_realtime_names_its_model(monkeypatch, llm, expected):
    realtime = Mock()
    monkeypatch.setattr(voice_session.openai.realtime, "RealtimeModel", realtime)
    monkeypatch.setattr(voice_session, "AgentSession", Mock())
    await voice_session.create_session({"llm": llm}, "realtime")
    assert realtime.call_args.kwargs["model"] == expected


@pytest.mark.asyncio
async def test_invalid_mode_fails_before_starting_models():
    with pytest.raises(ValueError, match="desconocido"):
        await voice_session.create_session({}, "invalid")


@pytest.mark.asyncio
async def test_pipeline_noise_settings_can_be_overridden(monkeypatch):
    whisper = SimpleNamespace(load=AsyncMock())
    monkeypatch.setattr(
        "eurus.adapters.audio.mlx_whisper.MlxWhisperSTT", Mock(return_value=whisper)
    )
    vad = Mock()
    session = Mock()
    monkeypatch.setattr(voice_session.inference, "VAD", vad)
    monkeypatch.setattr(voice_session, "AgentSession", session)
    monkeypatch.setattr(voice_session.openai, "LLM", Mock())
    monkeypatch.setattr(voice_session, "load_tts", AsyncMock())
    await voice_session.create_session(
        {
            "pipeline": {
                "vad": {"activation_threshold": 0.75},
                "interruption": {"min_duration": 1.0},
                "endpointing": {"min_delay": 0.25, "max_delay": 2.5},
            }
        },
        "pipeline",
    )
    assert vad.call_args.kwargs["activation_threshold"] == 0.75
    assert session.call_args.kwargs["turn_handling"]["interruption"]["min_duration"] == 1.0
    assert session.call_args.kwargs["turn_handling"]["endpointing"] == {
        "min_delay": 0.25,
        "max_delay": 2.5,
    }


@pytest.mark.asyncio
async def test_cloud_tts_selection_does_not_load_phonon(monkeypatch):
    import livekit.plugins

    monkeypatch.setenv("EURUS_ELEVENLABS_API_KEY", "test-not-used")
    speech = Mock(aclose=AsyncMock())
    selected = Mock(return_value=speech)
    plugin = SimpleNamespace(TTS=selected)
    monkeypatch.setitem(sys.modules, "livekit.plugins.elevenlabs", plugin)
    monkeypatch.setattr(livekit.plugins, "elevenlabs", plugin, raising=False)
    monkeypatch.setattr(
        "eurus.adapters.audio.phonon.PhononTTS",
        Mock(side_effect=AssertionError("Phonon must not load")),
    )
    monkeypatch.setattr(
        "eurus.adapters.audio.mlx_whisper.MlxWhisperSTT",
        Mock(return_value=Mock(load=AsyncMock(), aclose=AsyncMock())),
    )
    monkeypatch.setattr(voice_session.inference, "VAD", Mock(return_value=Mock(aclose=AsyncMock())))
    acquired = await voice_session._load_voice({"pipeline": {"tts_provider": "elevenlabs"}})
    try:
        assert acquired[1] is speech
        selected.assert_called_once()
    finally:
        await voice_session.close_components(acquired)


@pytest.mark.asyncio
async def test_pipeline_selects_mlx_whisper_with_configured_options(monkeypatch):
    whisper = SimpleNamespace(load=AsyncMock())
    constructor = Mock(return_value=whisper)
    monkeypatch.setattr("eurus.adapters.audio.mlx_whisper.MlxWhisperSTT", constructor)
    session = Mock()
    monkeypatch.setattr(voice_session, "AgentSession", session)
    monkeypatch.setattr(voice_session.inference, "VAD", Mock())
    monkeypatch.setattr(voice_session.openai, "LLM", Mock())
    monkeypatch.setattr(voice_session, "load_tts", AsyncMock())
    await voice_session.create_session(
        {"pipeline": {"stt_provider": "mlx_whisper", "mlx_whisper": {"model": "base"}}},
        "pipeline",
    )
    constructor.assert_called_once_with(model="base")
    whisper.load.assert_awaited_once()
    assert session.call_args.kwargs["stt"] is whisper
    assert session.call_args.kwargs["turn_handling"]["turn_detection"] is not None


@pytest.mark.asyncio
async def test_vad_turn_detection_skips_the_local_model(monkeypatch):
    whisper = SimpleNamespace(load=AsyncMock())
    monkeypatch.setattr(
        "eurus.adapters.audio.mlx_whisper.MlxWhisperSTT", Mock(return_value=whisper)
    )
    eot, session = Mock(), Mock()
    monkeypatch.setattr(voice_session.inference, "TurnDetector", eot)
    monkeypatch.setattr(voice_session.inference, "VAD", Mock())
    monkeypatch.setattr(voice_session, "AgentSession", session)
    monkeypatch.setattr(voice_session.openai, "LLM", Mock())
    monkeypatch.setattr(voice_session, "load_tts", AsyncMock())
    await voice_session.create_session({"pipeline": {"turn_detection": "vad"}}, "pipeline")
    eot.assert_not_called()
    assert session.call_args.kwargs["turn_handling"]["turn_detection"] == "vad"
    assert "turn_detection" not in session.call_args.kwargs


def _closable(**attrs):
    return SimpleNamespace(aclose=AsyncMock(), **attrs)


@pytest.mark.asyncio
async def test_swap_voice_closes_the_old_engines_before_loading_the_new_ones(monkeypatch):
    from eurus.adapters.livekit.stt_backlog import BacklogSTT

    order = []
    batch = voice_session.stt.STTCapabilities(streaming=False, interim_results=False)
    old_whisper = Mock(spec=voice_session.stt.STT, capabilities=batch)
    old_whisper.aclose = AsyncMock(side_effect=lambda: order.append("close"))
    old = BacklogSTT(stt=old_whisper, vad=_closable())
    old.policy = "latest"
    old_tts, brain = _closable(), object()
    agent = SimpleNamespace(update_options=Mock())
    session = SimpleNamespace(
        current_agent=agent, _eurus_components=(brain, old, old_tts, old._vad)
    )
    new_whisper = Mock(spec=voice_session.stt.STT, capabilities=batch)
    new_tts, new_vad = _closable(), _closable()

    async def load(config):
        order.append("load")
        return new_whisper, new_tts, new_vad

    monkeypatch.setattr(voice_session, "_load_voice", load)
    await voice_session.swap_voice(session, {"pipeline": {"stt_provider": "macos_stt"}})
    assert order == ["close", "load"]
    old_tts.aclose.assert_awaited_once()
    old._vad.aclose.assert_awaited_once()
    held = (*session._eurus_components, session._stt, session._tts, session._vad)
    assert not any(
        h in (old, old_whisper, old_tts, old._vad) for h in held
    )  # nothing unused stays alive
    swapped = agent.update_options.call_args.kwargs
    backlog = swapped["stt"]
    assert isinstance(backlog, BacklogSTT) and backlog._stt is new_whisper
    assert backlog.policy == "latest"  # handed over
    assert swapped["tts"] is new_tts and swapped["vad"] is new_vad
    assert session._eurus_components == (brain, backlog, new_tts, new_vad)
    assert (session._stt, session._tts, session._vad) == (backlog, new_tts, new_vad)


@pytest.mark.asyncio
async def test_swap_voice_in_text_mode_replaces_the_deferred_resources():
    from eurus.adapters.livekit.deferred_voice import VoiceResources

    agent = SimpleNamespace(update_options=Mock())
    old = VoiceResources(AsyncMock(), tts_streaming=True)
    session = SimpleNamespace(current_agent=agent, _eurus_voice=old, _eurus_components=(1,))
    await voice_session.swap_voice(session, {"pipeline": {"tts_provider": "elevenlabs"}})
    assert old.closed and session._eurus_voice is not old
    assert session._eurus_voice.tts_streaming is False  # follows the new engine
    assert agent.update_options.call_args.kwargs["tts"] is session._eurus_voice.tts
    assert session._eurus_components == (1,)  # the deferred voice owns its components
