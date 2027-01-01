"""Live appliers (design D4): a change reaches the dict or object the component reads."""

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

from eurus.application import transcript
from eurus.bootstrap import worker


async def _configure_tool_search(options, embedder_factory=None):
    pass


def _build():
    voice = SimpleNamespace(
        cfg={"name": "Eurus", "aliases": ["euros"], "fuzzy_threshold": 0.8, "spoken_cap": 600},
        agents_cfg={"auto_reply": True, "auto_reply_limit": 4},
    )
    runtime = SimpleNamespace(
        session=SimpleNamespace(update_options=Mock()),
        _spawn=Mock(side_effect=lambda coro: coro.close()),
        agent=SimpleNamespace(
            files={"roots": ["~"], "max_file_mb": 20, "max_image_side": 1568},
            place_options={"level": "app", "exclude": []},
            configure_tool_search=Mock(side_effect=_configure_tool_search),
        ),
        reader=SimpleNamespace(opts={"auto_resume": True, "lead_seconds": 1.0}),
    )
    screen = SimpleNamespace(width=1280)
    return voice, runtime, screen, worker._agent_config(runtime, voice, screen)


def test_live_sections_update_in_place_and_session_ones_wait(monkeypatch):
    voice, runtime, screen, config = _build()
    monkeypatch.setattr(transcript, "LIMIT", 40)
    assert config.set({"code_agents.auto_reply_limit": 2})["applied"] == [
        "code_agents.auto_reply_limit"
    ]
    assert voice.agents_cfg["auto_reply_limit"] == 2  # AcpVoice reads this dict per notice
    assert config.set({"bridge.aliases": ["eurus", "euros"]})["ok"]
    assert voice.cfg["aliases"] == ["eurus", "euros"] and voice.cfg["name"] == "Eurus"
    assert config.set({"pipeline.endpointing.min_delay": 0.3})["ok"]
    endpointing = runtime.session.update_options.call_args.kwargs["endpointing_opts"]
    assert endpointing["min_delay"] == 0.3 and endpointing["mode"] == "dynamic"
    assert config.set({"files.max_file_mb": 5})["ok"]
    assert runtime.agent.files["max_file_mb"] == 5 and runtime.agent.files["roots"] == ["~"]
    assert config.set({"reading.auto_resume": False})["ok"]
    assert runtime.reader.opts["auto_resume"] is False
    assert config.set({"screen.width": 640})["ok"]
    assert screen.width == 640
    assert config.set({"place.level": "content", "place.exclude": ["Signal"]})["ok"]
    assert runtime.agent.place_options == {"level": "content", "exclude": ["Signal"]}
    assert config.set({"conversation.resume_limit": 10})["ok"]
    assert transcript.LIMIT == 10
    # A change of engine swaps the voice in the background; nothing waits for a restart.
    reply = config.set({"pipeline.tts_provider": "macos_tts"})
    assert reply["applied"] == ["pipeline.tts_provider"] and reply["pendingRestart"] == []
    runtime._spawn.assert_called_once()
    # The LLM engine still waits for the next session.
    reply = config.set({"pipeline.llm_model": "x"})
    assert reply["applied"] == [] and reply["pendingRestart"] == ["pipeline.llm_model"]


def test_engine_change_swaps_the_voice_with_the_full_config(monkeypatch):
    swapped = []

    async def swap_voice(session, config):
        swapped.append((session, config))

    monkeypatch.setattr("eurus.adapters.livekit.factory.swap_voice", swap_voice)
    voice, runtime, screen, _ = _build()
    runtime._spawn = asyncio.run
    base = {"pipeline": {"tts_provider": "phonon"}, "reading": {"voice": "ana"}}
    config = worker._agent_config(runtime, voice, screen, base)
    config.set({"pipeline.stt_provider": "macos_stt"})
    ((session, cfg),) = swapped
    assert session is runtime.session and cfg["reading"] == {"voice": "ana"}
    assert cfg["pipeline"]["stt_provider"] == "macos_stt"


def test_without_reader_the_reading_section_waits_for_the_next_session():
    voice, runtime, screen, _ = _build()
    runtime.reader = None
    config = worker._agent_config(runtime, voice, screen)
    assert "reading" not in config.appliers
    assert config.set({"reading.auto_resume": False})["pendingRestart"] == ["reading.auto_resume"]


def test_tool_search_rebuilds_the_agent_now_and_never_takes_a_model_path():
    _, runtime, _, config = _build()
    reply = config.set({"tool_search.enabled": True, "tool_search.top_k": 5})
    assert reply["ok"] and reply["pendingRestart"] == []
    options, factory = runtime.agent.configure_tool_search.call_args.args
    # config.yaml points at e5-small: a missing folder only logs and stays lexical
    assert options["enabled"] and options["top_k"] == 5 and callable(factory)
    runtime._spawn.assert_called_once()
    reply = config.set({"tool_search.embeddings.path": "/tmp/model"})
    assert reply == {"ok": False, "error": "read_only", "setting": "tool_search.embeddings.path"}
