import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from eurus.bootstrap import local, worker
from eurus.config.settings import settings_from_dict


@pytest.mark.asyncio
@pytest.mark.parametrize("wake_mode", ["off", "acoustic", "text"])
async def test_worker_uses_shared_lifecycle_and_retains_host_greeting(monkeypatch, wake_mode):
    closed = asyncio.Event()
    stopped = asyncio.Event()
    stopped.set()
    runtime = SimpleNamespace(
        agent=Mock(),
        start=AsyncMock(),
        stopped=stopped,
        session=Mock(generate_reply=Mock()),
        bus=Mock(emit=AsyncMock()),
        state=SimpleNamespace(session_id="worker"),
        wake=None,
        mcp=Mock(),
        _spawn=lambda coro: coro.close(),
    )

    @asynccontextmanager
    async def open_runtime(settings, mcp_servers=None, token_source=None):
        try:
            yield runtime
        finally:
            closed.set()

    settings = Mock(
        data={},
        log_path="unused",
        mcp_servers=(),
        tasks={},
        routines={},
        reviews={},
        projects_dir=Path(),
    )
    runtime.agent.base_tools = []
    monkeypatch.setattr(local, "open_runtime", open_runtime)
    monkeypatch.setattr("eurus.config.settings.load_settings", Mock(return_value=settings))
    monkeypatch.setattr("eurus.adapters.observability.logging.setup_logger", Mock())
    participant = SimpleNamespace(
        register_rpc_method=Mock(), perform_rpc=AsyncMock(return_value='{"tools": []}')
    )
    ctx = SimpleNamespace(
        room=SimpleNamespace(
            name="room",
            metadata="",
            local_participant=participant,
            on=Mock(),
            register_byte_stream_handler=Mock(),
        ),
        connect=AsyncMock(),
        shutdown=Mock(),
        wait_for_participant=AsyncMock(
            return_value=SimpleNamespace(identity="user", attributes={})
        ),
    )
    runtime.agent.tools = []
    runtime.agent.tts_provider = None
    runtime.agent.update_tools = AsyncMock()
    runtime.agent.update_instructions = AsyncMock()
    runtime.agent.rebuild = AsyncMock()
    runtime.session.on = Mock(return_value=lambda cb: cb)
    monkeypatch.setattr("eurus.agent.prompts.build_instructions", Mock(return_value="x"))
    if wake_mode != "off":  # asleep with or without a detector: Eurus does not greet
        from eurus.application.wake import WakeState

        def start_wake_word(settings, bridge):
            loaded = asyncio.get_running_loop().create_future()
            loaded.set_result(object() if wake_mode == "acoustic" else None)
            return WakeState(), loaded

        monkeypatch.setattr(worker, "_start_wake_word", start_wake_word)
        runtime.attach_wake = lambda wake, detector: setattr(runtime, "wake", wake)
    await worker.entrypoint(ctx)
    if wake_mode != "off":
        runtime.agent.enable_wake.assert_called_once()
        runtime.session.generate_reply.assert_not_called()
        assert runtime.wake.acoustic is (wake_mode == "acoustic")
        return
    assert participant.perform_rpc.call_args.kwargs["method"] == "getCapabilities"
    runtime.start.assert_awaited_once()
    assert runtime.start.call_args.kwargs["room"] is ctx.room
    ctx.connect.assert_awaited_once()
    ctx.shutdown.assert_called_once()  # a closed session does not stay in the room
    assert {call.args[0] for call in participant.register_rpc_method.call_args_list} == {
        "externalVoice",
        "getAgentConfig",
        "notify",
        "noticeOpened",
        "setAgentConfig",
        "resetContext",
        "skillList",
        "skillSet",
        "oauthChanged",
        "toolSet",
        "toolGroups",
        "setOutputMode",
        "setBridge",
        "setDictation",
        "setAwake",
        "settingsList",
        "settingsSet",
        "flowList",
        "flowGet",
        "flowSave",
        "flowDelete",
        "flowOptions",
        "flowRuns",
        "flowRun",
        "flowAction",
        # Past conversations (adapters/livekit/conversation_history.py).
        "conversationList",
        "conversationRead",
        "conversationResume",
        "conversationCompact",
        "conversationDelete",
        # Ajustes → «Memoria» (adapters/livekit/memory_rpc.py).
        "memoryStatus",
        "memorySources",
        "memoryPieces",
        "memorySearch",
        "memoryBuild",
        # Clients watch Eurus's terminals (adapters/livekit/terminal_relay.py).
        "terminalList",
        "terminalOpen",
        "terminalInput",
        "terminalResize",
        "terminalDetach",
        "terminalClose",
        # And the code-agent sessions of the core (adapters/livekit/acp_relay.py).
        "acpSessions",
        "acpOpen",
        "acpClose",
        "acpPrompt",
        "acpCancel",
        "acpCreate",
        "acpEnd",
        "acpRespond",
        "acpRequests",
        "acpOlder",
        "taskList",
        "taskGet",
        "taskAction",
        # Ajustes → «Registro para entrenar» (adapters/livekit/dataset_rpc.py).
        "datasetInfo",
        "datasetClear",
        "clientTiming",  # how long data took to reach the screen (docs/observability.md)
        "routineList",
        "routineSave",
        "routineDelete",
        "routineRun",
        "routineSession",
    }
    runtime.session.generate_reply.assert_called_once()
    assert "Greet" in runtime.session.generate_reply.call_args.kwargs["instructions"]
    assert closed.is_set()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "metadata, saved, resumed",
    [
        ('{"resume": true}', [("user", "hola"), ("assistant", "qué tal")], True),
        ("", [("user", "hola")], False),  # no flag: a clean start empties the file
        ('{"resume": true}', [], False),  # flag without transcript: clean start
    ],
)
async def test_worker_resumes_only_on_request_with_a_saved_transcript(
    monkeypatch, tmp_path, metadata, saved, resumed
):
    from livekit.agents import llm

    from eurus.application import transcript

    monkeypatch.setattr(transcript, "PATH", tmp_path / "conversation.json")
    transcript.save(saved)
    stopped = asyncio.Event()
    stopped.set()
    agent = Mock(chat_ctx=llm.ChatContext(), tools=[], tts_provider=None)
    agent.update_chat_ctx = AsyncMock()
    agent.update_tools = AsyncMock()
    agent.update_instructions = AsyncMock()
    agent.rebuild = AsyncMock()
    from eurus.application.state import ConversationState

    runtime = SimpleNamespace(
        agent=agent,
        start=AsyncMock(),
        stopped=stopped,
        session=Mock(generate_reply=Mock(), _activity=None),
        bus=Mock(emit=AsyncMock()),
        state=ConversationState(),
        wake=None,
        mcp=Mock(),
        _spawn=lambda coro: coro.close(),
    )

    @asynccontextmanager
    async def open_runtime(settings, mcp_servers=None, token_source=None):
        yield runtime

    settings = Mock(
        data={},
        log_path="unused",
        mcp_servers=(),
        tasks={},
        routines={},
        reviews={},
        projects_dir=Path(),
    )
    runtime.agent.base_tools = []
    monkeypatch.setattr(local, "open_runtime", open_runtime)
    monkeypatch.setattr("eurus.config.settings.load_settings", Mock(return_value=settings))
    monkeypatch.setattr("eurus.adapters.observability.logging.setup_logger", Mock())
    monkeypatch.setattr("eurus.agent.prompts.build_instructions", Mock(return_value="x"))
    # configure() would point PATH at the real storage dir; keep the tmp one.
    monkeypatch.setattr(transcript, "configure", lambda path, limit: None)
    participant = SimpleNamespace(
        register_rpc_method=Mock(), perform_rpc=AsyncMock(return_value='{"tools": []}')
    )
    ctx = SimpleNamespace(
        room=SimpleNamespace(
            name="room",
            metadata=metadata,
            local_participant=participant,
            on=Mock(),
            register_byte_stream_handler=Mock(),
        ),
        connect=AsyncMock(),
        shutdown=Mock(),
        wait_for_participant=AsyncMock(
            return_value=SimpleNamespace(identity="user", attributes={})
        ),
    )
    runtime.session.on = Mock(return_value=lambda cb: cb)
    await worker.entrypoint(ctx)
    greeting = runtime.session.generate_reply.call_args.kwargs["instructions"]
    if resumed:
        ctx_items = agent.update_chat_ctx.call_args.args[0].items
        assert [(i.role, i.text_content) for i in ctx_items] == saved
        assert list(runtime.state.messages) == saved and "Resume" in greeting
    else:
        agent.update_chat_ctx.assert_not_awaited()
        assert "Greet" in greeting and transcript.load() == []


@pytest.mark.asyncio
async def test_shared_composition_releases_session_when_audio_construction_fails(monkeypatch):
    session = Mock(aclose=AsyncMock())
    monkeypatch.setattr(
        "eurus.adapters.livekit.factory.create_session", AsyncMock(return_value=session)
    )
    audio = Mock(side_effect=RuntimeError("device unavailable"))
    with pytest.raises(RuntimeError, match="device unavailable"):
        async with local.open_runtime(settings_from_dict({}), audio_factory=audio):
            pytest.fail("should not start")
    session.aclose.assert_awaited_once()


def test_cli_loads_environment_before_launching_livekit(monkeypatch):
    from livekit import agents

    from eurus import cli

    calls = []
    monkeypatch.setattr("sys.argv", ["eurus", "dev"])
    load = Mock(side_effect=lambda **kwargs: calls.append("environment"))
    monkeypatch.setattr("eurus.config.settings.load_settings", load)
    monkeypatch.setattr(
        agents.cli, "run_app", Mock(side_effect=lambda options: calls.append("launcher"))
    )
    cli.main()
    load.assert_called_once_with(environment=True)
    assert calls == ["environment", "launcher"]


@pytest.mark.asyncio
async def test_rpc_set_output_mode_and_reset_report_the_operation_result():
    import json

    registered = {}
    participant = SimpleNamespace(
        register_rpc_method=lambda name, fn: registered.__setitem__(name, fn)
    )
    interaction = SimpleNamespace(task=None, launch=Mock(), set_mode=Mock())
    result = SimpleNamespace(code="mode_complete")
    runtime = SimpleNamespace(interaction=interaction, state=SimpleNamespace(result=result))

    async def done():
        return None

    def set_mode(mode):
        interaction.task = asyncio.ensure_future(done())
        return True

    interaction.set_mode.side_effect = set_mode
    worker._register_rpc(participant, runtime)
    reply = json.loads(
        await registered["setOutputMode"](SimpleNamespace(payload='{"mode": "text"}'))
    )
    assert reply == {"ok": True, "code": "mode_complete"}
    interaction.set_mode.assert_called_once_with("text")
    reply = json.loads(await registered["setOutputMode"](SimpleNamespace(payload='{"mode": "x"}')))
    assert reply["ok"] is False
    result.code = "reset_failed"
    interaction.launch.return_value = False
    reply = json.loads(await registered["resetContext"](SimpleNamespace(payload="{}")))
    assert reply == {"ok": False, "code": "reset_failed"}


def _fake_agent():
    """The worker's view of the agent: flags and client tools in, `rebuild` publishes them."""
    from eurus.agent import prompts

    agent = SimpleNamespace(
        tools=[],
        spec_tools=[],
        client_tools=[],
        prompt_flags={},
        spec_focus=None,
        spec_options={"max_depth": 3, "context_limit": 12000},
    )

    async def rebuild():
        prompts.build_instructions(**agent.prompt_flags)
        agent.tools = list(agent.client_tools)

    agent.rebuild = rebuild
    return agent


ACP_MANIFEST = {
    "tools": [
        {
            "namespace": "acp",
            "name": "send",
            "rpc_method": "sendToAcp",
            "description": "d",
            "input_schema": {"type": "object"},
        }
    ]
}


@pytest.mark.asyncio
async def test_voice_only_client_and_acp_host_share_the_room(monkeypatch, tmp_path):
    """The sessions are the core's: `bridge` and the delegation guidance don't wait for a
    client; the participant that declares `acp` only hosts the windows."""
    from eurus.adapters.livekit.acp_rpc import AcpVoice

    manifests = {"phone": {"tools": []}, "desktop": ACP_MANIFEST}

    async def perform_rpc(**kw):
        import json

        return json.dumps(manifests[kw["destination_identity"]])

    handlers = {}
    room = SimpleNamespace(
        local_participant=SimpleNamespace(perform_rpc=AsyncMock(side_effect=perform_rpc)),
        remote_participants={"phone": SimpleNamespace(identity="phone")},
        on=lambda name, cb: handlers.__setitem__(name, cb),
    )
    agent = _fake_agent()
    state = SimpleNamespace(bridge=None, bridge_label="", conversation_id=0, session_id="s")
    runtime = SimpleNamespace(agent=agent, state=state, bus=Mock(emit=AsyncMock()), session=Mock())
    build = Mock(return_value="x")
    monkeypatch.setattr("eurus.agent.prompts.build_instructions", build)
    voice = AcpVoice(room, runtime)
    await worker._attach_client_tools(room, runtime, "phone", voice=voice)
    assert voice.host is None and [t.id for t in agent.tools] == ["bridge"]
    assert build.call_args.kwargs["code_agents"] is True
    room.remote_participants["desktop"] = SimpleNamespace(identity="desktop")
    await handlers["participant_connected"](SimpleNamespace(identity="desktop"))
    assert voice.host == "desktop" and voice._client_identity() == "desktop"
    state.bridge = "acp-1"
    await handlers["participant_disconnected"](SimpleNamespace(identity="desktop"))
    assert voice.host is None and state.bridge == "acp-1"  # the session outlives the client
    assert "bridge" in {t.id for t in agent.tools}


def _content_show(types):
    return {
        "tools": [
            {
                "namespace": "content",
                "name": "show",
                "rpc_method": "showContent",
                "description": "d",
                "input_schema": {"type": "object"},
                "metadata": {"supportedTypes": types},
            }
        ]
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(("types", "expected"), [(["text", "pdf"], True), (["text"], False)])
async def test_pdf_source_follows_the_client_manifest(monkeypatch, types, expected):
    import json

    async def perform_rpc(**kw):
        return json.dumps(_content_show(types))

    room = SimpleNamespace(
        local_participant=SimpleNamespace(perform_rpc=AsyncMock(side_effect=perform_rpc)),
        remote_participants={},
        on=lambda name, cb: None,
    )
    agent = _fake_agent()
    runtime = SimpleNamespace(agent=agent)
    build = Mock(return_value="x")
    monkeypatch.setattr("eurus.agent.prompts.build_instructions", build)
    await worker._attach_client_tools(room, runtime, "desktop", voice=None)
    assert "pdf" not in build.call_args.kwargs  # PDF guidance follows the `pdf` context now
    assert (agent.pdf_source is not None) is expected


@pytest.mark.asyncio
async def test_set_bridge_rpc_and_bridged_text_input():
    import json

    registered = {}
    participant = SimpleNamespace(
        register_rpc_method=lambda name, fn: registered.__setitem__(name, fn)
    )
    voice = SimpleNamespace(
        host=None,
        bridge_enter=AsyncMock(return_value="bridge_on"),
        bridge_exit=AsyncMock(return_value="bridge_off"),
        route_turn=AsyncMock(return_value=None),
        direct_note=lambda: None,
        queue=SimpleNamespace(voice=Mock()),
    )
    runtime = SimpleNamespace(
        interaction=None,
        state=SimpleNamespace(interaction_mode="voice"),
        agent=SimpleNamespace(acp=voice),
        session=SimpleNamespace(interrupt=AsyncMock(), generate_reply=Mock()),
    )
    worker._register_rpc(participant, runtime, voice=voice)
    payload = '{"active": true, "session": "acp-1", "participant": "desktop"}'
    reply = json.loads(await registered["setBridge"](SimpleNamespace(payload=payload)))
    assert reply == {"ok": True, "code": "bridge_on"} and voice.host == "desktop"
    voice.bridge_enter.assert_awaited_once_with("acp-1", fresh=True)
    reply = json.loads(await registered["setBridge"](SimpleNamespace(payload='{"active": false}')))
    assert reply == {"ok": True, "code": "bridge_off"}
    voice.bridge_enter.return_value = "no_session"
    reply = json.loads(await registered["setBridge"](SimpleNamespace(payload="{}")))
    assert reply == {"ok": False, "code": "no_session"}
    voice.queue.voice.wake.assert_called_once_with()  # the button also works with Eurus asleep
    # chat text under the bridge goes to the agent; with the name it reaches the model
    await worker._on_text(runtime, "añade tests")
    runtime.session.generate_reply.assert_not_called()
    voice.route_turn.return_value = "qué hora es"
    await worker._on_text(runtime, "Eurus, qué hora es")
    runtime.session.generate_reply.assert_called_once_with(user_input="qué hora es")


@pytest.mark.asyncio
async def test_typed_text_wakes_eurus():
    from eurus.application.wake import WakeState

    wake = WakeState(acoustic=False)
    runtime = SimpleNamespace(
        state=SimpleNamespace(interaction_mode="voice"),
        agent=SimpleNamespace(wake=wake),
        session=SimpleNamespace(interrupt=AsyncMock(), generate_reply=Mock()),
    )
    await worker._on_text(runtime, "hola")
    assert wake.awake
    runtime.session.generate_reply.assert_called_once_with(user_input="hola")  # nothing added


@pytest.mark.asyncio
async def test_refresh_keeps_active_spec_and_its_tools():
    from eurus.agent.agent import EurusVoiceAgent

    async def perform_rpc(**kw):
        import json

        return json.dumps(_content_show(["markdown"]))

    handlers = {}
    room = SimpleNamespace(
        local_participant=SimpleNamespace(perform_rpc=AsyncMock(side_effect=perform_rpc)),
        remote_participants={},
        on=lambda name, cb: handlers.__setitem__(name, cb),
    )
    agent = EurusVoiceAgent()
    await agent.rebuild()
    await worker._attach_client_tools(room, SimpleNamespace(agent=agent), "desktop", voice=None)
    assert "client_content_show" in {t.id for t in agent.tools}
    await handlers["participant_disconnected"](SimpleNamespace(identity="desktop"))
    assert "client_content_show" not in {t.id for t in agent.tools}


# ─── Specs window: shared focus attribute and data RPCs (add-spec-window) ────

FOCUS = {
    "root": "/tmp/assistant",
    "project": "assistant",
    "tree": "openspec",
    "change": "a",
    "artifact": "tasks",
    "status": "in-progress",
    "done": 1,
    "total": 2,
}


@pytest.mark.asyncio
async def test_the_place_attribute_is_kept_in_memory_and_bad_values_clear_it():
    import json

    async def perform_rpc(**kw):
        return json.dumps({"tools": []})

    handlers = {}
    place = {"eurus.state.place": json.dumps({"app": "Terminal"})}
    desktop = SimpleNamespace(identity="desktop", attributes=place)
    room = SimpleNamespace(
        local_participant=SimpleNamespace(perform_rpc=AsyncMock(side_effect=perform_rpc)),
        remote_participants={"desktop": desktop},
        on=lambda name, cb: handlers.__setitem__(name, cb),
    )
    agent = _fake_agent()
    await worker._attach_client_tools(room, SimpleNamespace(agent=agent), "desktop", voice=None)
    assert agent.place == {"app": "Terminal"}  # inherited on attach
    titled = {"app": "Safari", "window": "Apple"}
    cases = ((json.dumps(titled), titled), ("not json", None), ("[1]", None))
    for raw, want in cases:
        await handlers["participant_attributes_changed"]({"eurus.state.place": raw}, desktop)
        await asyncio.sleep(0)
        assert agent.place == want


@pytest.mark.asyncio
async def test_specs_focus_attribute_is_kept_in_memory_never_in_the_prompt(monkeypatch):
    import json

    async def perform_rpc(**kw):
        return json.dumps({"tools": []})

    handlers = {}
    attributes = {"eurus.state.specs": json.dumps(FOCUS)}
    desktop = SimpleNamespace(identity="desktop", attributes=attributes)
    room = SimpleNamespace(
        local_participant=SimpleNamespace(perform_rpc=AsyncMock(side_effect=perform_rpc)),
        remote_participants={"desktop": desktop},
        on=lambda name, cb: handlers.__setitem__(name, cb),
    )
    agent = _fake_agent()
    build = Mock(return_value="x")
    monkeypatch.setattr("eurus.agent.prompts.build_instructions", build)
    await worker._attach_client_tools(room, SimpleNamespace(agent=agent), "desktop", voice=None)
    assert agent.spec_focus == FOCUS  # inherited on attach
    assert "spec_focus" not in build.call_args.kwargs
    desktop.attributes["eurus.state.specs"] = json.dumps(FOCUS | {"change": "b", "done": 2})
    await handlers["participant_attributes_changed"]({"eurus.state.specs": "..."}, desktop)
    await asyncio.sleep(0)
    assert agent.spec_focus["change"] == "b"
    desktop.attributes["eurus.state.specs"] = ""
    await handlers["participant_attributes_changed"]({"eurus.state.specs": ""}, desktop)
    await asyncio.sleep(0)
    assert agent.spec_focus is None
    desktop.attributes["eurus.state.specs"] = json.dumps(FOCUS)
    await handlers["participant_attributes_changed"]({"eurus.state.specs": "..."}, desktop)
    await asyncio.sleep(0)
    assert agent.spec_focus == FOCUS
    await handlers["participant_disconnected"](desktop)
    await asyncio.sleep(0)
    assert agent.spec_focus is None
    desktop.attributes["eurus.state.specs"] = "{not json"
    await handlers["participant_attributes_changed"]({"eurus.state.specs": "x"}, desktop)
    await asyncio.sleep(0)
    assert agent.spec_focus is None


# ─── Tool contexts leave with their client (add-tool-contexts, design D9) ─────────────


@pytest.mark.asyncio
async def test_host_disconnect_keeps_code_while_the_core_has_sessions():
    from eurus.adapters.livekit.acp_rpc import AcpVoice
    from eurus.agent.agent import EurusVoiceAgent

    async def perform_rpc(**kw):
        import json

        return json.dumps(ACP_MANIFEST)

    handlers = {}
    room = SimpleNamespace(
        local_participant=SimpleNamespace(perform_rpc=AsyncMock(side_effect=perform_rpc)),
        remote_participants={"desktop": SimpleNamespace(identity="desktop")},
        on=lambda name, cb: handlers.__setitem__(name, cb),
    )
    agent = EurusVoiceAgent()
    state = SimpleNamespace(bridge=None, bridge_label="", conversation_id=0, session_id="s")
    runtime = SimpleNamespace(agent=agent, state=state, bus=Mock(emit=AsyncMock()), session=Mock())
    voice = AcpVoice(room, runtime)
    agent.acp = voice
    await worker._attach_client_tools(room, runtime, "desktop", voice=voice)
    agent.registry.set_state("core", "acp_sessions", 1)
    await agent.rebuild()
    assert {"acp_send", "bridge"} <= {t.id for t in agent.tools}
    await handlers["participant_disconnected"](SimpleNamespace(identity="desktop"))
    await agent.apply_pending()
    assert "code" in agent.registry.active and "acp_send" in {t.id for t in agent.tools}
    agent.registry.set_state("core", "acp_sessions", 0)  # the last session ended
    await agent.apply_pending()
    assert agent.registry.active == set()


def test_reading_hold_follows_the_reader_state():
    from eurus.bootstrap.local import reading_hold

    reader = SimpleNamespace(state="paused")
    hold = reading_hold(reader)
    assert hold()
    reader.state = "interrupted"
    assert hold()
    reader.state = "idle"
    assert not hold()


@pytest.mark.asyncio
async def test_rpc_agent_config_publishes_pages_and_applies_live_changes():
    import json

    from eurus.config.remote import AgentConfig

    registered = {}
    participant = SimpleNamespace(
        register_rpc_method=lambda name, fn: registered.__setitem__(name, fn)
    )
    config = AgentConfig()
    agents_cfg = {"auto_reply": True, "auto_reply_limit": 4}
    config.appliers["code_agents"] = agents_cfg.update
    worker._register_rpc(participant, SimpleNamespace(), config=config)
    page = json.loads(await registered["getAgentConfig"](SimpleNamespace(payload="{}")))
    assert {"schema", "values", "origin", "credentials", "pendingRestart", "next"} <= page.keys()
    assert page["next"] and page["schema"][0]["path"] == "voice.mode"
    last = json.loads(
        await registered["getAgentConfig"](SimpleNamespace(payload='{"offset": 1000}'))
    )
    assert last["schema"] == [] and last["next"] is None
    reply = json.loads(
        await registered["setAgentConfig"](
            SimpleNamespace(payload='{"changes": {"code_agents.auto_reply_limit": 2}}')
        )
    )
    assert reply == {"ok": True, "applied": ["code_agents.auto_reply_limit"], "pendingRestart": []}
    assert agents_cfg["auto_reply_limit"] == 2
    reply = json.loads(
        await registered["setAgentConfig"](
            SimpleNamespace(payload='{"changes": {"pipeline.tts_provider": "macos_tts"}}')
        )
    )
    assert reply == {"ok": True, "applied": [], "pendingRestart": ["pipeline.tts_provider"]}


@pytest.mark.asyncio
async def test_set_awake_toggles_the_wake_state_and_answers_off_without_a_model():
    import json

    from eurus.application.wake import WakeState

    registered = {}
    participant = SimpleNamespace(
        register_rpc_method=lambda name, fn: registered.setdefault(name, fn)
    )
    runtime = SimpleNamespace(wake=None)
    worker._register_rpc(participant, runtime)
    call = registered["setAwake"]
    off = json.loads(await call(SimpleNamespace(payload='{"awake": true}')))
    assert off == {"ok": False, "awake": True}
    runtime.wake = WakeState()
    assert json.loads(await call(SimpleNamespace(payload='{"awake": true}'))) == {
        "ok": True,
        "awake": True,
    }
    assert json.loads(await call(SimpleNamespace(payload='{"awake": false}')))["awake"] is False


@pytest.mark.asyncio
async def test_listening_attribute_follows_wake_and_sleep_or_reads_off():
    from eurus.application.wake import WakeState

    participant = SimpleNamespace(set_attributes=AsyncMock())
    runtime = SimpleNamespace(
        _spawn=lambda coro: asyncio.ensure_future(coro), agent=SimpleNamespace(on_turn=None)
    )

    def published(key="eurus.listening"):
        calls = participant.set_attributes.call_args_list
        return [c.args[0][key] for c in calls if key in c.args[0]]

    worker._wire_listening(participant, runtime, None)
    await asyncio.sleep(0)
    assert published() == ["off"]
    participant.set_attributes.reset_mock()
    wake = WakeState()
    worker._wire_listening(participant, runtime, wake)
    wake.detected()
    wake.accepts_turn("Eurus, qué hora es")
    wake.sleep_requested()
    await asyncio.sleep(0)
    assert published() == ["asleep", "awake", "asleep"]
    runtime.agent.on_turn(False)
    runtime.agent.on_turn(True)
    await asyncio.sleep(0)
    assert published("eurus.turn") == ["1:dropped", "2:heard"]


@pytest.mark.asyncio
async def test_start_wake_word_needs_pipeline_and_enabled(tmp_path):
    from eurus.config.settings import bridge_options

    bridge = bridge_options({})
    realtime = settings_from_dict({"voice": {"mode": "realtime"}})
    assert worker._start_wake_word(realtime, bridge) == (None, None)
    disabled = settings_from_dict(
        {"voice": {"mode": "pipeline"}, "pipeline": {"wake_word": {"enabled": False}}}
    )
    assert worker._start_wake_word(disabled, bridge) == (None, None)
    missing = settings_from_dict(
        {
            "voice": {"mode": "pipeline"},
            "pipeline": {"wake_word": {"model_path": str(tmp_path / "eurus.onnx")}},
        }
    )
    wake, load = worker._start_wake_word(missing, bridge)
    assert wake.state == "asleep" and await load is None  # missing model: no detector


def test_attachments_come_from_the_stream_attribute():
    from types import SimpleNamespace as NS

    def event(attrs):
        return NS(info=NS(attributes=attrs))

    raw = '[{"name": "a.pdf", "path": "/x/a.pdf"}, {"name": "shot.png"}, "old.txt", 3]'
    assert worker._attachments(event({"eurus.attachments": raw})) == [
        {"name": "a.pdf", "path": "/x/a.pdf"},
        {"name": "shot.png"},
        {"name": "old.txt"},  # older clients: bare names
    ]
    assert worker._attachments(event({})) == []
    assert worker._attachments(event({"eurus.attachments": "no json"})) == []
    assert worker._attachments(NS(info=None)) == []


SHARING_MANIFESTS = {
    "phone": {
        "client": {"id": "eurus-ios", "form": "mobile", "os": "ios", "version": "1"},
        "tools": [
            {
                "namespace": "clipboard",
                "name": "read",
                "rpc_method": "readClipboard",
                "description": "Read the clipboard",
                "input_schema": {"type": "object"},
                "shared": True,
            }
        ],
    },
    "desktop": {
        "client": {"id": "eurus-desktop", "form": "desktop", "os": "macos", "version": "1"},
        "tools": [
            {
                "namespace": "acp",
                "name": "send",
                "rpc_method": "sendToAcp",
                "description": "Send to a code agent",
                "input_schema": {"type": "object"},
            },
            {
                "namespace": "content",
                "name": "show",
                "rpc_method": "showContent",
                "description": "Open a window",
                "input_schema": {"type": "object"},
                "shared": True,
            },
        ],
    },
}


@pytest.mark.asyncio
async def test_speaker_sees_its_natives_and_the_shared_tools_it_enabled(monkeypatch):
    import json

    from livekit.agents.llm import ToolContext

    async def perform_rpc(**kw):
        return json.dumps(SHARING_MANIFESTS[kw["destination_identity"]])

    handlers = {}
    local = SimpleNamespace(
        perform_rpc=AsyncMock(side_effect=perform_rpc), set_attributes=AsyncMock()
    )
    room = SimpleNamespace(
        local_participant=local,
        remote_participants={"phone": SimpleNamespace(identity="phone", attributes={})},
        on=lambda name, cb: handlers.__setitem__(name, cb),
    )
    agent = _fake_agent()
    linked = SimpleNamespace(identity="phone")
    session = SimpleNamespace(room_io=SimpleNamespace(linked_participant=linked))
    runtime = SimpleNamespace(agent=agent, session=session)
    monkeypatch.setattr("eurus.agent.prompts.build_instructions", Mock(return_value="x"))
    await worker._attach_client_tools(room, runtime, "phone", voice=None)
    room.remote_participants["desktop"] = SimpleNamespace(identity="desktop", attributes={})
    await handlers["participant_connected"](SimpleNamespace(identity="desktop"))

    names = lambda: set(ToolContext(agent.tools).function_tools)  # noqa: E731
    assert names() == {"client_clipboard_read"}  # the desktop's natives stay out
    published = json.loads(local.set_attributes.call_args.args[0]["eurus.shared_tools"])
    assert {t["name"] for t in published["tools"]} == {
        "client_eurus_ios_clipboard_read",
        "client_eurus_desktop_content_show",
    }

    enabled = {"eurus.shared_enabled": json.dumps({"tools": ["client_eurus_desktop_content_show"]})}
    await handlers["participant_attributes_changed"](enabled, room.remote_participants["phone"])
    assert names() == {"client_clipboard_read", "client_eurus_desktop_content_show"}

    await ToolContext(agent.tools).function_tools["client_eurus_desktop_content_show"](
        raw_arguments={"type": "text"}
    )
    assert local.perform_rpc.call_args.kwargs["destination_identity"] == "desktop"
    assert local.perform_rpc.call_args.kwargs["method"] == "showContent"

    await handlers["participant_disconnected"](SimpleNamespace(identity="desktop"))
    assert names() == {"client_clipboard_read"}
    published = json.loads(local.set_attributes.call_args.args[0]["eurus.shared_tools"])
    assert [t["name"] for t in published["tools"]] == ["client_eurus_ios_clipboard_read"]


def test_a_client_that_restarts_finds_its_session_and_one_that_hangs_up_closes_it():
    handlers = {}
    room = SimpleNamespace(
        name="room",
        remote_participants={},
        on=lambda name, cb: handlers.__setitem__(name, cb),
    )
    options = SimpleNamespace(close_on_disconnect=True)
    room_io = SimpleNamespace(_options=options, _participant_identity="desktop")
    runtime = SimpleNamespace(session=SimpleNamespace(room_io=room_io))
    rejoin = worker._keep_for_rejoin(room, runtime)
    rejoin.on_back = Mock()
    client = SimpleNamespace(identity="desktop", attributes={"eurus.rejoin": "1"})
    handlers["participant_attributes_changed"]({"eurus.rejoin": "1"}, client)
    assert options.close_on_disconnect is False

    handlers["participant_disconnected"](client)
    assert runtime.client_away is True
    handlers["participant_connected"](SimpleNamespace(identity="desktop", attributes={}))
    assert runtime.client_away is False
    rejoin.on_back.assert_called_once()

    client.attributes = {}  # hanging up clears it before leaving
    handlers["participant_attributes_changed"]({"eurus.rejoin": ""}, client)
    assert options.close_on_disconnect is True
