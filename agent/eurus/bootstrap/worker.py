"""Room composition; no settings, SDK or devices are loaded on import."""

import asyncio
import itertools
import json
import os
import time
import uuid
from functools import partial
from pathlib import Path
from types import SimpleNamespace


async def entrypoint(ctx):
    from livekit.agents import RoomInputOptions

    from eurus.adapters.livekit import (
        acp_rpc,
        card_orders,
        external_voice,
        notice_rpc,
        notify_rpc,
        settings_rpc,
        terminal_notice,
        tool_events,
    )
    from eurus.adapters.livekit.acp_relay import AcpRelay
    from eurus.adapters.livekit.action_approval import ActionApprovals
    from eurus.adapters.livekit.flow_rpc import FlowEngine
    from eurus.adapters.livekit.screen import ScreenWatch
    from eurus.adapters.livekit.session import gate_preemptive_generation
    from eurus.adapters.livekit.terminal_relay import TerminalRelay
    from eurus.adapters.livekit.voice_judge import TURN, VoiceJudge
    from eurus.adapters.observability.logging import logger, setup_logger
    from eurus.bootstrap.local import open_runtime
    from eurus.code_agents import client as code_agents_client
    from eurus.config.mcp import servers_from_client
    from eurus.config.paths import FLOW_RUNS_DIR
    from eurus.config.settings import (
        bridge_options,
        conversation_options,
        load_settings,
        place_options,
        screen_options,
    )
    from eurus.terminals import client as terminals_client

    settings = load_settings(environment=True)
    settings.validate_credentials()
    setup_logger(
        level=settings.data.get("logging", {}).get("level", "INFO"), log_file=settings.log_path
    )
    await ctx.connect()
    from eurus.adapters.observability import tracing

    if tracing.setup(ctx.room.name):  # EURUS_OTEL_ENDPOINT: turns and LLM calls to Phoenix
        logger.info("Tracing on | endpoint={}", os.environ["EURUS_OTEL_ENDPOINT"])
        ctx.add_shutdown_callback(lambda: asyncio.to_thread(tracing.flush))
    bridge = bridge_options(settings.data.get("bridge", {}))
    wake, detector_load = _start_wake_word(settings, bridge)  # loads beside Whisper
    conversation = conversation_options(settings.data.get("conversation", {}))
    _configure_conversation(conversation)
    screen = ScreenWatch(ctx.room, screen_options(settings.data.get("screen", {}))["width"])
    # The desktop client ships its selected MCP servers in the room metadata.
    extra = servers_from_client(ctx.room.metadata)
    # A disabled config.yaml entry yields to the client's entry with the same id.
    enabled_ids = {c.id for c in settings.mcp_servers if c.enabled}
    servers = tuple(
        c for c in settings.mcp_servers if c.enabled or c.id not in {s.id for s in extra}
    ) + tuple(s for s in extra if s.id not in enabled_ids)
    from eurus.adapters.livekit.oauth import room_token_source

    async with open_runtime(
        settings, mcp_servers=servers, token_source=room_token_source(ctx.room)
    ) as runtime:
        await runtime.bus.emit("ROOM_CONNECTED", {"room": ctx.room.name})
        images = _register_images(ctx.room, runtime)  # before typed turns can wait on it
        await runtime.start(
            runtime.agent,
            room=ctx.room,
            room_input_options=RoomInputOptions(
                noise_cancellation=_noise_cancellation(),
                text_input_cb=lambda session, event: _on_text(
                    runtime, event.text, images, _attachments(event)
                ),
            ),
        )
        rejoin = _keep_for_rejoin(ctx.room, runtime)
        voice = acp_rpc.register(
            ctx.room.local_participant,
            ctx.room,
            runtime,
            bridge=bridge,
            code_agents=settings.code_agents,
            builder=settings.skill_builder,
        )
        card_orders.register(runtime, voice, settings.data.get("pipeline") or {})
        from eurus.application import settings_registry

        async def set_auto_reply(value: bool) -> None:
            voice.agents_cfg["auto_reply"] = value

        settings_registry.on_apply("code_agents.auto_reply", set_auto_reply)
        notify_rpc.register(ctx.room.local_participant, runtime)  # same queue as ACP
        notice_rpc.register(ctx.room.local_participant, runtime)
        pipeline = settings.data.get("pipeline") or {}  # the brain's provider and model
        judge = VoiceJudge(pipeline)
        voice.live.judge = VoiceJudge(pipeline, TURN, "eurus-judge-panel")
        external_voice.register(ctx.room.local_participant, runtime, voice, judge)
        runtime.mcp.approvals = ActionApprovals(
            voice, VoiceJudge(pipeline, session="eurus-judge-approval")
        )
        # Flows: general tools; their ACP stages ride on `voice` (add-agent-flows D4, D8).
        flows = FlowEngine(
            voice=voice,
            emit=voice._emit,
            voice_llm=lambda: runtime.session.llm,
            known_tools=lambda: set(runtime.agent.candidates()),
            tool_source=runtime.agent.candidates,
            tool_session=lambda: runtime.session,
            publish=lambda attrs: ctx.room.local_participant.set_attributes(attrs),
            runs_dir=FLOW_RUNS_DIR,
        )
        flows.register(ctx.room.local_participant)  # the «Flujos» window (D9)
        task_engine = _register_tasks(ctx.room, runtime, voice, flows, settings)
        routines = _register_routines(ctx.room, runtime, voice, settings)
        reviews = _register_reviews(runtime, voice, settings)
        routines.before = reviews.tick
        # Clients watch Eurus's terminals (the shells live in the terminal host).
        TerminalRelay(ctx.room, terminals_client.get()).register()
        terminal_notice.register(runtime, terminals_client.get())  # `done` → notice
        # And its code-agent sessions (the core owns them; the desktop talks to it directly).
        AcpRelay(ctx.room, code_agents_client.get()).register()
        settings_rpc.register(ctx.room.local_participant, runtime._spawn)  # «Agente» tab
        tool_events.register(ctx.room, runtime)  # its tool calls (and their media) to the chat
        if getattr(runtime, "context_view", None) is not None:
            runtime.context_view.register(ctx.room.local_participant)  # snapshot on open
        voice.flows = runtime.agent.flows = flows
        await runtime.agent.rebuild()
        runtime.agent.screen = screen
        runtime.agent.place_options.update(place_options(settings.data.get("place", {})))
        on_reset = _reset_hook(ctx.room.local_participant, runtime, voice.clear)
        runtime.on_reset = on_reset  # the model's new_conversation shares the RPC hook
        gate_preemptive_generation()  # bridged turns never start a preemptive reply
        config = _agent_config(runtime, voice, screen, settings.data)
        config.appliers["tasks"] = task_engine.options.update
        config.appliers["routines"] = routines.options.update
        config.appliers["reviews"] = reviews.options.update
        _register_rpc(
            ctx.room.local_participant, runtime, on_reset=on_reset, voice=voice, config=config
        )
        _register_oauth(ctx.room.local_participant, runtime, servers)
        from eurus.adapters.livekit import conversation_history, dataset_rpc, memory_rpc

        # The «Conversaciones» window: saved conversations, apart from the live context view.
        conversation_history.register(ctx.room.local_participant, runtime, on_reset)
        memory_rpc.register(ctx.room.local_participant, runtime)  # Ajustes → «Memoria»
        dataset_rpc.register(ctx.room.local_participant)  # Ajustes → «Registro para entrenar»
        publisher = asyncio.create_task(_publish_context(ctx.room.local_participant, runtime.state))
        if wake is not None:
            detector = await detector_load
            wake.acoustic = detector is not None  # no model: the transcript alone wakes Eurus
            runtime.agent.enable_wake(wake)
            runtime.attach_wake(wake, detector)
            await runtime.agent.rebuild()  # `sleep` and `stay_silent` join the published tools
        _wire_listening(ctx.room.local_participant, runtime, runtime.wake)
        _watch_stretch(runtime, voice.queue, conversation["break_after_hours"])
        participant = await ctx.wait_for_participant()
        _gate_backlog(ctx, runtime, participant)
        rejoin.on_back = voice.queue.poke  # notices that waited for the client go now
        await _attach_client_tools(
            ctx.room,
            runtime,
            participant.identity,
            voice=voice,
            agent_mcp={c.id for c in settings.mcp_servers},
        )
        await flows.restore()  # runs cut by a restart: paused, same sessions, the user is told
        # `llm_provider: acp`: the agent session opens now, not on the first turn, with the
        # tools already attached for its first `tools/list`.
        from eurus.adapters.livekit.acp_llm import AcpLLM

        if isinstance(runtime.session.llm, AcpLLM):
            asyncio.create_task(runtime.session.llm.warm(list(runtime.agent.tools)))
        # The desktop app asks for text mode on connect, before setOutputMode exists here.
        if participant.attributes.get("eurus.output_mode") == "text":
            runtime.interaction.set_mode("text")
            if runtime.interaction.task is not None:
                await runtime.interaction.task
        greeting = await _opening(runtime, ctx.room.metadata)
        if runtime.wake is None or runtime.wake.awake:  # asleep: wait for "Eurus" in silence
            runtime.session.generate_reply(instructions=greeting)
        routines.start()
        logger.info("Session running | session={}", runtime.state.session_id)
        await runtime.stopped.wait()
        publisher.cancel()
        screen.close()
        flows.close()  # its runs are free for the next call to restore
        task_engine.close()
        routines.close()
    # The session is over (hung up, or the model failed): Eurus leaves the room, so an app that
    # restarts does not come back to a call nobody attends.
    ctx.shutdown(reason="session closed")


GREETING = "Greet the user in one sentence, in character and in the user's language."
RESUME_GREETING = (
    "Resume the conversation in one sentence, in the language of the previous messages; "
    "do not introduce yourself."
)


async def _opening(runtime, metadata: str | None) -> str:
    """How Eurus opens the session; the greeting instructions.

    A client that restarted itself asks to resume (`resume: true`): its transcript comes back
    and the last context file keeps being written. Otherwise, with a context file, Eurus offers
    to resume it and waits for the answer (docs/conversation-resume.md); without one, a greeting.
    """
    from loguru import logger

    from eurus.adapters.livekit.conversation_context import ResumeOffer, load_history
    from eurus.application import context_files, transcript

    last = context_files.last()
    saved = transcript.load() if transcript.wants_resume(metadata) else []
    if saved:
        context_files.start(last[0] if last else None)
        count = await load_history(runtime, last[0]) if last else 0
        if not count:  # saved by an older Eurus: from now on its messages are kept too
            count = await transcript.restore(runtime, saved)
            for role, text in saved:
                context_files.message(role, text)
        logger.info("Conversation resumed | messages={}", count)
        return RESUME_GREETING
    tail = transcript.load()
    transcript.clear()
    context_files.start()
    if last is None:
        return GREETING
    greeted = runtime.wake is None or runtime.wake.awake
    runtime.agent.resume_offer = ResumeOffer(runtime, last[0], last[1], tail, greeted)
    await runtime.agent.rebuild()
    logger.info("Offering to resume the last conversation | id={}", last[0])
    return runtime.agent.resume_offer.instructions()


def _configure_conversation(options: dict) -> None:
    from eurus.application import context_files, transcript

    transcript.configure(options["transcript"], options["resume_limit"])
    context_files.configure(
        options["context_dir"],
        options["context_max_bytes"],
        options["context_keep"],
        options["context_window"],
    )


def _start_wake_word(settings, bridge):
    """The asleep state and its detector load task; (None, None) when it cannot apply.

    Only the pipeline has a turn hook to gate (a realtime model answers the audio itself).
    The detector calls back from its thread, so `detected` hops onto the event loop.
    """
    from eurus.adapters.audio import wakeword
    from eurus.application.wake import WakeState

    options = settings.wake_word
    if settings.engine != "pipeline" or not options["enabled"]:
        return None, None
    wake = WakeState(
        name=bridge["name"],
        aliases=bridge["aliases"],
        threshold=bridge["fuzzy_threshold"],
        sleep_after=options["sleep_after_seconds"],
        reply_window=options["reply_window_seconds"],
    )
    from eurus.adapters import wake_address

    pipeline = settings.data.get("pipeline", {})
    wake.classify = wake_address.create(
        bridge["name"],
        bridge["aliases"],
        pipeline.get("llm_provider", "openai"),
        pipeline.get("llm_model"),
    )
    loop = asyncio.get_running_loop()

    def on_detect() -> None:
        loop.call_soon_threadsafe(wake.detected)

    return wake, asyncio.create_task(asyncio.to_thread(wakeword.load, options, on_detect))


REJOIN_ATTRIBUTE = "eurus.rejoin"  # set by a client that restarts into the same room


def _keep_for_rejoin(room, runtime):
    """A client with `eurus.rejoin` that leaves without clearing it (its app restarts) finds the
    session as it was: only then the SDK does not close it. Hanging up clears it first. If nobody
    comes back, LiveKit closes the empty room (`departure_timeout`) and the job ends with it.

    While it is away `runtime.client_away` holds the notices (`LiveKitVoice.is_safe`).
    """
    from loguru import logger

    state = SimpleNamespace(on_back=None)
    left: set[str] = set()

    def marked(participant) -> bool:
        return bool((participant.attributes or {}).get(REJOIN_ATTRIBUTE))

    def update(participant) -> None:
        # The SDK reads this option when the participant leaves; it has no public setter.
        runtime.session.room_io._options.close_on_disconnect = not marked(participant)

    def linked(participant) -> bool:
        return participant.identity == runtime.session.room_io._participant_identity

    def on_attributes(changed, participant) -> None:
        if REJOIN_ATTRIBUTE in changed and linked(participant):
            update(participant)

    def on_left(participant) -> None:
        if linked(participant) and marked(participant):
            left.add(participant.identity)
            runtime.client_away = True
            logger.info("Cliente fuera | se espera su regreso | room={}", room.name)

    def on_joined(participant) -> None:
        if participant.identity not in left:
            return
        left.discard(participant.identity)
        runtime.client_away = False
        logger.info("Cliente de vuelta en la misma sala | room={}", room.name)
        if state.on_back is not None:
            state.on_back()

    room.on("participant_attributes_changed", on_attributes)
    room.on("participant_disconnected", on_left)
    room.on("participant_connected", on_joined)
    for participant in (getattr(room, "remote_participants", None) or {}).values():
        if marked(participant):  # it was set while the models loaded
            update(participant)
    return state


LISTENING_ATTRIBUTE = "eurus.listening"
FLOOR_ATTRIBUTE = "eurus.floor"  # here | elsewhere: another client holds the floor
TURN_ATTRIBUTE = "eurus.turn"
RESET_ATTRIBUTE = "eurus.reset"  # new value per reset; the client clears its transcript


def _reset_hook(participant, runtime, clear):
    """`clear` plus a new `eurus.reset` value, so the client learns of resets it did not start."""

    async def on_reset() -> None:
        await clear()
        runtime._spawn(participant.set_attributes({RESET_ATTRIBUTE: str(time.time_ns())}))

    return on_reset


def _end_dictation(runtime):
    """The only way out of a dictation (RPC, or its client left): what was said until now is
    dictated, what comes next is for Eurus. Returns the STT that made the cut, if it can."""
    agent = runtime.agent
    if not agent.dictation:  # the client also sends `false` on connect
        return None
    agent.dictation, agent.dictation_by, agent.dictation_end = False, None, time.time()
    if getattr(runtime, "proactive", None) is not None:
        runtime.proactive.poke()  # the notices that waited
    stt = getattr(getattr(runtime, "session", None), "stt", None)
    if not hasattr(stt, "end_dictation"):
        return None
    stt.end_dictation()
    return stt


def _gate_backlog(ctx, runtime, participant) -> None:
    """Asleep or muted the STT keeps only the newest phrase; muting closes the phrase in
    progress, which reaches Eurus as the only audio. With several clients
    connected, the last one to join or open its microphone is the only one heard
    (stt_backlog.py)."""
    from livekit import rtc
    from loguru import logger

    from eurus.adapters.livekit.stt_backlog import (
        BacklogSTT,
        backlog_policy,
        claim_floor,
        floor_holder,
        mic_muted,
        release_floor,
    )

    stt = runtime.session.stt
    if not isinstance(stt, BacklogSTT):
        return
    room = ctx.room
    external = runtime.agent.external

    def listen_to(who) -> None:
        stt.policy = backlog_policy(
            who,
            runtime.wake,
            room.name,
            lambda: runtime.agent.dictation or (external is not None and bool(external.holder)),
        )
        if external is not None:
            external.blocked = lambda: (
                "elsewhere"
                if floor_holder() not in (None, room.name)
                else "mic_muted"
                if mic_muted(who)
                else None
            )

    listen_to(participant)
    if not mic_muted(participant):
        claim_floor(room.name)

    def is_user_mic(who, publication) -> bool:
        return (
            who.identity == participant.identity
            and publication.source == rtc.TrackSource.SOURCE_MICROPHONE
        )

    def on_muted(who, publication) -> None:
        if is_user_mic(who, publication):
            logger.info("Micrófono | silenciado | room={}", room.name)
            stt.close_phrase()  # what was being said still reaches Eurus, alone

    def on_mic_opened(who, publication) -> None:
        if is_user_mic(who, publication):
            logger.info("Micrófono | activado | room={}", room.name)
            claim_floor(room.name)

    def on_rejoined(who) -> None:
        # The same client after its app restarted: a new object, with the microphone it has now.
        if who.identity == participant.identity:
            listen_to(who)

    async def release(*_) -> None:
        release_floor(room.name)

    async def publish_floor() -> None:
        """`eurus.floor` = here | elsewhere: the client without the floor says so. Polled,
        because the floor changes in another room's worker process."""
        last = None
        while True:
            holder = floor_holder()
            value = "elsewhere" if holder and holder != room.name else "here"
            if value != last:
                try:
                    await room.local_participant.set_attributes({FLOOR_ATTRIBUTE: value})
                    last = value
                except Exception as exc:
                    logger.warning("Attribute {} not published | {}", FLOOR_ATTRIBUTE, exc)
            await asyncio.sleep(1)

    runtime._spawn(publish_floor())
    room.on("track_muted", on_muted)
    room.on("track_unmuted", on_mic_opened)
    room.on("participant_connected", on_rejoined)
    room.on("track_published", lambda publication, who: on_mic_opened(who, publication))
    ctx.add_shutdown_callback(release)


def _wire_listening(participant, runtime, wake) -> None:
    """`eurus.listening` mirrors the wake state on every change: asleep, awake, or off.
    `eurus.turn` = `<n>:heard|dropped` per user turn, so the client hides what was dropped."""
    from loguru import logger

    async def publish(key: str, value: str) -> None:
        try:
            await participant.set_attributes({key: value})
        except Exception as exc:
            logger.warning("Attribute {} not published | {}", key, exc)

    if wake is not None:
        wake.on_change = lambda state: runtime._spawn(publish(LISTENING_ATTRIBUTE, state))
    runtime._spawn(publish(LISTENING_ATTRIBUTE, wake.state if wake is not None else "off"))
    turns = itertools.count(1)
    runtime.agent.on_turn = lambda heard: runtime._spawn(
        publish(TURN_ATTRIBUTE, f"{next(turns)}:{'heard' if heard else 'dropped'}")
    )


BREAK_NOTE = (
    "The user has been working for about {hours:.0f} hours in a row. When a moment comes that "
    "does not cut what they are doing, suggest a break once, warmly and in your own words (eat, "
    "move, rest their eyes). If they prefer to go on, respect it and do not bring it up again."
)


def _watch_stretch(runtime, queue, hours: float) -> None:
    """Care for the user's health: after `hours` in a row, one note for the summary (`digest`:
    Eurus picks the moment). The signals are the turns heard and the changes of program."""
    from eurus.application.mailbox import Entry
    from eurus.application.stretch import Stretch

    stretch = runtime.stretch = Stretch(hours * 3600)
    heard_before = runtime.agent.on_turn

    def on_turn(heard: bool) -> None:
        if heard:
            stretch.seen()
        if heard_before is not None:
            heard_before(heard)

    async def watch() -> None:
        while True:
            await asyncio.sleep(60)
            if (worked := stretch.due()) is not None:
                text = BREAK_NOTE.format(hours=worked)
                await queue.post(
                    Entry("eurus", "break", f"break-{time.time():.0f}", text, priority="digest")
                )

    runtime.agent.on_turn = on_turn
    runtime._spawn(watch())


def _register_tasks(room, runtime, voice, flows, settings):
    """Task tracking: the `task` and `code_start` tools, its RPCs and its due notices."""
    from eurus.adapters.livekit.task_rpc import TaskEngine, TaskNotices, users_turn, users_words
    from eurus.code_agents import client as code_agents_client
    from eurus.tools import acp_tool

    def user_ordering() -> bool:
        """The turn is the user's, not a notice or an agent's answer being told."""
        if voice.queue.playing or voice._answerable is not None:
            return False
        return users_turn(runtime.session.history.items)

    engine = TaskEngine(
        settings.projects_dir,
        code_agents_client.get(),
        options=dict(settings.tasks),
        queue=voice.queue,
        publish=lambda attrs: room.local_participant.set_attributes(attrs),
        user_ordering=user_ordering,
        users_words=lambda: users_words(runtime.session.history.items),
        flows=flows,
        voice_llm=lambda: runtime.session.llm,
        connected=lambda: bool(room.remote_participants),
        ask_user=lambda question, options: voice.ask_card(
            f"task-{uuid.uuid4().hex[:8]}", question, options
        ),
        active_card=lambda: runtime.agent.active_project,
    )
    voice.queue.sources["tasks"] = TaskNotices(runtime, engine)
    engine.register(room.local_participant)
    acp_tool.TRACKER = flows.tasks = voice.questions.tasks = engine
    runtime.agent.base_tools += engine.tools  # published by the `rebuild` that follows
    runtime.agent.tasks = engine  # the live state reads the open tasks from it
    return engine


def _register_routines(room, runtime, voice, settings):
    from eurus.adapters.livekit.routines import RoutineEngine
    from eurus.application.routines import RoutineStore
    from eurus.config import paths
    from eurus.tools.projects_tool import project_folders

    engine = RoutineEngine(
        runtime,
        RoutineStore(paths.ROUTINES_PATH),
        queue=voice.queue,
        options=dict(settings.routines),
        pipeline=settings.data.get("pipeline") or {},
        connected=lambda: bool(room.remote_participants),
        projects=partial(project_folders, settings.projects_dir),
    )
    engine.register(room.local_participant)
    runtime.agent.routine_engine = engine  # the `routines` tool acts on it by voice
    return engine


def _register_reviews(runtime, voice, settings):
    from eurus.adapters.livekit.reviews import ReviewEngine
    from eurus.config import paths

    engine = ReviewEngine(
        runtime,
        settings.projects_dir,
        paths.REVIEWS_PATH,
        queue=voice.queue,
        options=dict(settings.reviews),
    )
    runtime.agent.base_tools += engine.tools
    return engine


def _agent_config(runtime, voice, screen, base: dict | None = None):
    """Remote configuration (docs/agent-config.md): the `live` sections update the component
    that already holds them; everything else waits for the next session (design D4)."""
    from eurus.adapters.livekit.factory import swap_voice
    from eurus.agent import dataset
    from eurus.bootstrap.local import _embedder_factory
    from eurus.config.remote import AgentConfig

    config = AgentConfig()
    config.appliers = {
        # A new STT/TTS engine: the old one closes (models freed) and the new one loads,
        # in the background; `set` answers at once.
        "pipeline": lambda p: runtime._spawn(
            swap_voice(runtime.session, {**(base or {}), "pipeline": p})
        ),
        "code_agents": voice.agents_cfg.update,
        "bridge": voice.cfg.update,
        "pipeline.endpointing": lambda o: runtime.session.update_options(endpointing_opts=o),
        "files": runtime.agent.files.update,
        "notes": lambda o: runtime._spawn(runtime.agent.notes.configure(o)),
        "screen": lambda o: setattr(screen, "width", o["width"]),
        "place": runtime.agent.place_options.update,
        "conversation": _configure_conversation,
        "dataset": dataset.configure,
        # A new index and a rebuild: the published tools and the prompt change in this turn.
        "tool_search": lambda o: runtime._spawn(
            runtime.agent.configure_tool_search(o, _embedder_factory(o))
        ),
    }
    reader = getattr(runtime, "reader", None)
    if reader is not None:
        config.appliers["reading"] = reader.opts.update
    runtime.agent.config = config  # the `settings` tool reads and changes it by voice
    return config


def _running(tools: dict[str, str]) -> str:
    """The phrase for the last of Eurus's own running tools; empty when none."""
    from eurus.application.doing import doing

    return doing("", list(tools.values())[-1], "") if tools else ""


async def _publish_context(participant, state, interval: float = 0.5) -> None:
    """Mirror the context fraction and what Eurus is doing into participant attributes; only
    writes on change, so a tool shorter than `interval` never shows."""
    from loguru import logger

    sent: dict[str, str] = {}
    while True:
        attributes = {
            "eurus.context.used": f"{state.context_used:.2f}",
            "eurus.context.size": str(state.context_window or 0),
            # The exact prompt of the last model call (the fraction moves in 2 000-token steps).
            "eurus.context.tokens": str(state.context_tokens),
            # Empty deletes the attribute: no tool running.
            "eurus.tool": state.doing or _running(state.running_tools),
            # The last turn got no reply (the model failed); gone with the next turn.
            "eurus.failed": "1" if state.error else "",
        }
        if attributes != sent:
            try:
                await participant.set_attributes(attributes)
                sent = attributes
            except Exception as exc:  # a failed write retries on the next tick
                logger.warning("Context attributes not published | {}", exc)
        await asyncio.sleep(interval)


def _noise_cancellation():
    """BVC exists only on LiveKit Cloud; importing the plugin registers a global filter that
    fails to authorize against a self-hosted server, so do not even import it there."""
    if ".livekit.cloud" not in os.environ.get("LIVEKIT_URL", ""):
        return None
    from livekit.plugins import noise_cancellation

    return noise_cancellation.BVC()


SPECS_ATTRIBUTE = "eurus.state.specs"
STATE_PREFIX = "eurus.state."
JSON_STATE = {
    "specs",
    "windows",
    "viewer",
    "place",
}  # documents with their own schema, not counters
WINDOWS_ATTRIBUTE = "eurus.state.windows"
# Where the user is: `{"app": "Terminal", "window": "zsh"}` (live-state.md).
PLACE_ATTRIBUTE = "eurus.state.place"


def _place(raw) -> dict | None:
    """The client's place document, or None when it tells none."""
    try:
        value = json.loads(raw) if raw else None
    except ValueError:
        value = None
    return value if isinstance(value, dict) and value.get("app") else None


def _state_value(raw: str):
    """An attribute value as `set_state` takes it: "" is unknown; a non-integer is passed on
    so the registry rejects it with its one warning."""
    if raw == "":
        return None
    return int(raw) if raw.isdigit() else raw


async def _attach_client_tools(room, runtime, identity: str, voice=None, agent_mcp=()) -> None:
    """Capability handshake: each client's UI tools join the agent's own; they leave with it.

    The participant that declares `acp` becomes the code-agent host: the windows `AcpVoice`
    opens (approved commands) go to it. The sessions themselves are the core's (docs/acp.md).
    """
    import asyncio
    import contextlib

    from livekit.agents.llm import ToolContext
    from loguru import logger

    from eurus.adapters.livekit.client_tools import (
        WindowGuard,
        fetch_manifest,
        parse_manifest,
        wrap_tools,
    )
    from eurus.adapters.livekit.mcp_manage import McpManageHook
    from eurus.adapters.livekit.reading_pdf import PdfSource
    from eurus.adapters.livekit.shared_tools import (
        CATALOG_ATTRIBUTE,
        ENABLED_ATTRIBUTE,
        SharedCatalog,
        catalog_entry,
    )
    from eurus.agent.contexts import ContextRegistry
    from eurus.agent.windows import WindowState
    from eurus.application import event_types as ET
    from eurus.application.events import emit

    agent = runtime.agent
    reserved = set(ToolContext(list(agent.tools)).function_tools)  # client tools are client_*
    attached: dict[str, list] = {}  # participant identity -> its tools
    namespaces: dict[str, set[str]] = {}  # participant identity -> declared tool namespaces
    pdf_viewers: set[str] = set()  # participants whose content.show declares the "pdf" type
    focus_owner: str | None = None  # participant whose `eurus.state.specs` specs_focus reads
    clients: dict[str, dict] = {}  # participant identity -> its `client` block
    catalog = SharedCatalog()  # Tool Colector: native tools of the speaker + enabled shared
    registry = getattr(agent, "registry", None)
    if not isinstance(registry, ContextRegistry):
        registry = None  # an agent without contexts (test doubles)
    windows = getattr(agent, "windows", None) or WindowState()  # add-window-layer D6
    warned: set[str] = set()

    def apply_state(who: str, attributes: dict) -> bool:
        """`eurus.state.<key>` attributes → registry state signals (protocol D3)."""
        if registry is None:
            return False
        changed = False
        for key, raw in attributes.items():
            name = key[len(STATE_PREFIX) :] if key.startswith(STATE_PREFIX) else None
            if name and name.startswith("windows."):
                if key not in warned:  # derived by Eurus from the snapshot (add-window-layer D3)
                    warned.add(key)
                    logger.warning("Reserved state attribute ignored | {}", key)
            elif name and name not in JSON_STATE:
                changed |= registry.set_state(who, name, _state_value(str(raw)))
        return changed

    async def on_windows(who: str, diff) -> bool:
        """A window change: derived counts become state signals and `ET.WINDOWS` is emitted.
        True when a context changed."""
        if diff is None or registry is None:
            return False
        counts = windows.counts(who)
        changed = False
        for type_, n in counts.items():
            changed |= registry.set_state(who, f"windows.{type_}", n)
        payload = {
            "opened": [w.id for w in diff.opened],
            "closed": [w.id for w in diff.closed],
            # Type and title of each window that opened or closed (conversation context lines).
            "windows": {
                w.id: {"type": w.type, "title": w.title} for w in diff.opened + diff.closed
            },
            "active": diff.active_after,
            "counts": counts,
        }
        bound = agent.event_context().bind() if getattr(agent, "event_context", None) else None
        with bound or contextlib.nullcontext():
            await emit(ET.WINDOWS, payload)
        return changed

    def read_windows(who: str, raw: str | None):
        return windows.apply(who, raw) if raw and windows.declared(who) else None

    def linked() -> str | None:
        """The speaker: the participant the session listens to (RoomIO), None before it links
        one."""
        try:
            identity = runtime.session.room_io.linked_participant.identity
        except Exception:
            return None
        return identity if isinstance(identity, str) else None

    def pick_client() -> None:
        """The speaker's client type rules; until it declares one, the first that did."""
        speaker = linked()
        first = speaker if speaker in clients else next(iter(clients), None)
        agent.client = clients.get(first)
        if registry is not None:
            client = agent.client
            registry.client = (client["form"], client["os"]) if client else None

    def read_focus(who: str) -> dict | None:
        """The specs window publishes what the user looks at as a participant attribute."""
        participant = (getattr(room, "remote_participants", None) or {}).get(who)
        raw = (getattr(participant, "attributes", None) or {}).get(SPECS_ATTRIBUTE, "")
        try:
            value = json.loads(raw) if raw else None
        except ValueError:
            value = None
        return value if isinstance(value, dict) and value.get("root") else None

    async def refresh() -> None:
        # Client-specific guidance only while a client can actually act on it; `rebuild`
        # is the single path for instructions and tools, so the active spec survives.
        visible = catalog.visible_for(linked())
        code_agents = voice is not None
        # `bridge` is Eurus's own, like the sessions it talks to (they live in the core).
        bridge = [voice.bridge_tool] if voice is not None else []
        agent.client_tools = visible + bridge
        agent.prompt_flags = {
            "code_agents": code_agents,
            "screen_share": any("screen" in ns for ns in namespaces.values()),
            "specs": any("specs" in ns for ns in namespaces.values()),
            "windows": bool(windows.types),
        }
        await agent.rebuild()
        # The reading tool reads a PDF through a client that has the viewer.
        viewer = next(iter(pdf_viewers), None)
        runtime.agent.pdf_source = (
            (lambda path, page: PdfSource.open(room, viewer, path, page)) if viewer else None
        )

    async def publish_catalog() -> None:
        """`eurus.shared_tools` on Eurus's participant: what every client offers."""
        set_attributes = getattr(room.local_participant, "set_attributes", None)
        if set_attributes is None:
            return
        try:
            await set_attributes({CATALOG_ATTRIBUTE: catalog.encoded()})
        except Exception as exc:
            logger.warning("Shared tools catalog not published | {}", exc)

    def enable_shared(who: str, raw: str | None) -> None:
        warning = catalog.enable(who, raw)
        if warning:
            logger.warning("Shared tools | participant={} | {}", who, warning)

    async def on_attributes(changed: dict, participant) -> None:
        nonlocal focus_owner
        if ENABLED_ATTRIBUTE in changed:
            enable_shared(participant.identity, changed[ENABLED_ATTRIBUTE])
            await refresh()
        state_changed = apply_state(participant.identity, changed)
        if WINDOWS_ATTRIBUTE in changed:
            diff = read_windows(participant.identity, changed[WINDOWS_ATTRIBUTE])
            state_changed |= await on_windows(participant.identity, diff)
        if state_changed:
            await agent.rebuild()
        if PLACE_ATTRIBUTE in changed:
            agent.place = _place(changed[PLACE_ATTRIBUTE])
            if (stretch := getattr(runtime, "stretch", None)) is not None:
                stretch.seen()  # switching programs: the user is there
        if SPECS_ATTRIBUTE not in changed:
            return
        focus = read_focus(participant.identity)
        if focus is None and focus_owner not in (None, participant.identity):
            return  # another client cleared its own, unrelated attribute
        agent.spec_focus = focus
        focus_owner = participant.identity if focus else None
        logger.info(
            "Specs focus | participant={} | root={} | target={}",
            participant.identity,
            (focus or {}).get("root"),
            (focus or {}).get("change") or (focus or {}).get("spec"),
        )

    async def attach(who: str) -> None:
        nonlocal focus_owner
        focus = read_focus(who)  # a reconnecting agent inherits the focus already published
        joined = (getattr(room, "remote_participants", None) or {}).get(who)
        if place := _place((getattr(joined, "attributes", None) or {}).get(PLACE_ATTRIBUTE)):
            agent.place = place
        if focus is not None:
            agent.spec_focus, focus_owner = focus, who
        try:
            manifest = await fetch_manifest(room, who)
        except Exception as exc:
            logger.warning("Capability handshake failed | participant={} | {}", who, exc)
            if focus is not None:
                await refresh()
            return
        if registry is not None:
            registry.detach_client(who)  # a reconnect declares everything again
        parsed = parse_manifest(manifest, registry.names if registry else (), reserved, owner=who)
        for warning in parsed.warnings:
            logger.warning("Client manifest | participant={} | {}", who, warning)
        guard = None
        if parsed.window_types:

            async def on_list(raw: str) -> None:
                if await on_windows(who, read_windows(who, raw)):
                    await agent.rebuild()

            guard = WindowGuard(parsed.targets, windows, on_list)
        tools = wrap_tools(room, who, parsed.tools, guard, McpManageHook(runtime, agent_mcp))
        shared = wrap_tools(room, who, parsed.shared, guard)
        if registry is not None:
            registry.attach_client(who, parsed)
            if parsed.client:
                clients[who] = parsed.client
            pick_client()
            participant = (getattr(room, "remote_participants", None) or {}).get(who)
            attributes = getattr(participant, "attributes", None) or {}
            apply_state(who, attributes)
            if parsed.window_types:
                windows.declare(who, parsed.window_types)
                await on_windows(who, read_windows(who, attributes.get(WINDOWS_ATTRIBUTE)))
        namespaces[who] = {
            str(t.get("namespace")) for t in manifest["tools"] if isinstance(t, dict)
        }
        shows = {
            kind
            for t in manifest["tools"]
            if isinstance(t, dict) and (t.get("namespace"), t.get("name")) == ("content", "show")
            for kind in (t.get("metadata") or {}).get("supportedTypes", [])
        }
        if "pdf" in shows:
            pdf_viewers.add(who)
        declared = {
            (t.get("namespace"), t.get("name")) for t in manifest["tools"] if isinstance(t, dict)
        }
        # The «Contexto en vivo» window: a `context` window type (`client_window` show
        # context) or, from older clients, `client_context_show`.
        context_window = ("context", "show") in declared or any(
            isinstance(w, dict) and w.get("type") == "context"
            for w in manifest.get("window_types") or []
        )
        if context_window and getattr(runtime, "context_view", None) is not None:
            runtime.context_view.bind(room, who)  # the «Contexto en vivo» window exists
        if "acp" in namespaces[who] and voice is not None:
            voice.host = who
            voice.windows = "content" in namespaces[who]
            tools, shared = voice.wrap_tools(tools), voice.wrap_tools(shared)
        attached[who] = tools
        client_id = (parsed.client or {}).get("id") or who
        catalog.offer(
            who,
            client_id,
            tools,
            [
                (catalog_entry(name, client_id, who, entry), tool)
                for (name, entry), tool in zip(parsed.shared, shared, strict=True)
            ],
        )
        participant = (getattr(room, "remote_participants", None) or {}).get(who)
        enable_shared(who, (getattr(participant, "attributes", None) or {}).get(ENABLED_ATTRIBUTE))
        pick_client()  # the speaker may have just declared its type
        await publish_catalog()
        await refresh()
        logger.info("Client tools attached | participant={} | tools={}", who, len(tools))

    async def detach(who: str) -> None:
        nonlocal focus_owner
        if focus_owner == who:
            agent.spec_focus, focus_owner = None, None
        # A dictation does not outlive its client: a restarted app comes back in a call, and its
        # `setDictation(false)` can arrive before Eurus is in the room, so it would never land.
        if getattr(agent, "dictation_by", None) == who:
            _end_dictation(runtime)
        attached.pop(who, None)
        catalog.withdraw(who)
        namespaces.pop(who, None)
        pdf_viewers.discard(who)
        if (
            getattr(runtime, "context_view", None) is not None
            and runtime.context_view.identity == who
        ):
            runtime.context_view.bind(None, None)
        clients.pop(who, None)
        if registry is not None:  # its contexts leave at the next turn change (design D9)
            if windows.declared(who):  # every window closes: its types' contexts leave
                counts = windows.counts(who)
                await on_windows(who, windows.forget(who))
                for type_ in counts:
                    registry.set_state(who, f"windows.{type_}", 0)
            registry.detach_client(who)
            pick_client()
            if not pdf_viewers:
                registry.release({"pdf"}, "client_left")
        if voice is not None and voice.host == who:
            voice.host, voice.windows = None, False  # the sessions stay in the core
        await publish_catalog()
        await refresh()

    room.on("participant_connected", lambda p: asyncio.create_task(attach(p.identity)))
    room.on("participant_disconnected", lambda p: asyncio.create_task(detach(p.identity)))
    room.on(
        "participant_attributes_changed",
        lambda changed, p: asyncio.create_task(on_attributes(changed, p)),
    )
    await attach(identity)


def _register_images(room, runtime) -> set[asyncio.Task]:
    """Images the user attaches in the text box (byte stream `eurus.image`) join the model
    context, downscaled like `look_at_screen` files. Returns the images still arriving: the
    typed turn they came with waits for them."""
    from loguru import logger

    from eurus.tools.files_tool import FileError, encode_image

    tasks: set[asyncio.Task] = set()

    async def receive(reader) -> None:
        name = reader.info.name
        opts = runtime.agent.files
        limit = opts["max_file_mb"] * 1024 * 1024
        raw = bytearray()
        async for chunk in reader:
            raw += chunk
            if len(raw) > limit:
                logger.warning("Dropped image over {} MB | {}", limit // 2**20, reader.info.name)
                return
        # A pasted image has no file: kept on disk, so a code agent can be handed its path.
        PASTED[name] = await asyncio.to_thread(_keep_pasted, name, bytes(raw))
        try:
            image = await asyncio.to_thread(
                encode_image, bytes(raw), reader.info.name, opts["max_image_side"]
            )
        except FileError as exc:
            logger.warning("Dropped image rejected | {} | {}", reader.info.name, exc)
            return
        await runtime.agent._attach(image.data_url, source=image.name)
        logger.info("Dropped image attached | {}", image.name)

    def on_stream(reader, _identity: str) -> None:
        task = asyncio.create_task(receive(reader))
        tasks.add(task)  # keep a reference until it finishes

        def done(t: asyncio.Task) -> None:
            tasks.discard(t)
            # The typed turn gathers these quietly: say why an image is missing.
            if not t.cancelled() and (exc := t.exception()) is not None:
                logger.opt(exception=exc).error("Dropped image failed | {}", reader.info.name)

        task.add_done_callback(done)

    room.register_byte_stream_handler("eurus.image", on_stream)
    return tasks


# Images received, by name: where `_keep_pasted` put them (used for those without a file, pasted).
# ponytail: every image is kept, even those that have a file; they are small (already shrunk)
# and go after a day. Two pasted with the same name in one message: the last one wins.
PASTED: dict[str, str] = {}
PASTED_DIR = Path("~/.eurus/tmp/attachments").expanduser()
PASTED_KEEP_S = 24 * 3600


def _keep_pasted(name: str, data: bytes) -> str:
    """Writes an attached image under `PASTED_DIR` (older ones go) and returns its path."""
    import secrets

    PASTED_DIR.mkdir(parents=True, exist_ok=True)
    for old in PASTED_DIR.iterdir():
        if time.time() - old.stat().st_mtime > PASTED_KEEP_S:
            old.unlink(missing_ok=True)
    path = PASTED_DIR / f"{secrets.token_hex(3)}-{Path(name).name}"
    path.write_bytes(data)
    return str(path)


def _some_path(name: str) -> dict:
    return {"path": PASTED[name]} if name in PASTED else {}


def _attachments(event) -> list[dict]:
    """The files attached to a typed message (text-stream attribute, not its text):
    `{name, path?}`; older clients send bare names."""

    raw = (event.info.attributes or {}).get("eurus.attachments") if event.info else None
    try:
        items = json.loads(raw) if raw else []
    except ValueError:
        return []
    out = []
    for i in items if isinstance(items, list) else []:
        item = {"name": i} if isinstance(i, str) else i
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            out.append(
                {k: v for k, v in item.items() if k in ("name", "path") and isinstance(v, str)}
            )
    return out


async def _on_text(
    runtime, text: str, images: set[asyncio.Task] = frozenset(), attachments: list[dict] = ()
) -> None:
    """Client text (lk.chat): interrupt like the SDK default; plain prose in text mode."""
    from eurus.application.conversation import TEXT_INSTRUCTIONS

    if images:  # its attached images were sent first: they join the context before the reply
        await asyncio.gather(*images, return_exceptions=True)
    from eurus.code_agents.ops import remember_attachments

    # Pasted images get the path they were kept at; `acp_send` hands these on as references.
    attachments = [a if a.get("path") else {**a, **_some_path(a["name"])} for a in attachments]
    remember_attachments(attachments)

    from eurus.tools.skills_tool import note_user_turn

    note_user_turn()
    if hasattr(runtime.agent, "apply_pending"):
        await runtime.agent.apply_pending()  # released contexts leave before this reply
    offer = getattr(runtime.agent, "resume_offer", None)
    if offer is not None:
        await offer.user_turn()
    voice = getattr(runtime.agent, "acp", None)
    if voice is not None:
        # Bridge: the agent may take the turn, and then gets its attachments too.
        # ponytail: images already in Eurus' context stay there; drop them if it confuses her.
        text = await voice.route_turn(text, attachments=bool(attachments))
        if text is None:
            return
    if attachments and hasattr(runtime.agent, "attach_names"):
        names = [f"{a['name']} ({a['path']})" if a.get("path") else a["name"] for a in attachments]
        await runtime.agent.attach_names(names)  # own context item, not the user's text
    await runtime.session.interrupt()
    wake = getattr(runtime.agent, "wake", None)
    if wake is not None:
        wake.set_awake(True)
        wake.user_turn()
    extra = {"instructions": TEXT_INSTRUCTIONS} if runtime.state.interaction_mode == "text" else {}
    runtime.session.generate_reply(user_input=text, **extra)


def _register_oauth(participant, runtime, servers) -> None:
    """`oauthChanged` from the app: an OAuth server signed in (connect it now and publish its
    tools) or signed out / expired (its tools leave). docs/oauth.md."""

    async def oauth_changed(data) -> str:
        payload = json.loads(data.payload or "{}")
        connection, status = str(payload.get("id")), payload.get("status")
        mcp = runtime.mcp
        known = [*(mcp.configs.values() if mcp is not None else ()), *servers]
        config = next((c for c in known if c.oauth == connection), None)
        if config is None or mcp is None:
            return json.dumps({"ok": False, "code": "not_found"})
        if status == "connected":
            code = await mcp.add_server(config)
        else:
            await mcp.remove_server(config.id)
            code = "removed"
        runtime.agent.mcp_tools = list(mcp.tools)
        await runtime.agent.rebuild()
        return json.dumps({"ok": code in ("ready", "removed"), "code": code})

    participant.register_rpc_method("oauthChanged", oauth_changed)


def _register_rpc(participant, runtime, on_reset=None, voice=None, config=None) -> None:
    """RPC any client calls on the agent; each returns {"ok": bool, "code": str}."""

    from eurus.config.remote import AgentConfig
    from eurus.config.settings import ConfigurationError

    config = config if config is not None else AgentConfig()

    async def finish(result) -> str:
        if result and runtime.interaction.task is not None:
            await runtime.interaction.task
        state = runtime.state.result
        return json.dumps(
            {
                "ok": state.code in ("reset_complete", "mode_complete", "unchanged"),
                "code": state.code,
            }
        )

    async def reset_context(data) -> str:
        if on_reset is not None:
            await on_reset()  # pending code-agent notices belong to the old conversation
        return await finish(runtime.interaction.launch("reset"))

    async def skill_list(data) -> str:
        # Written `/skill` commands in the client (names + descriptions for the autocomplete).
        from eurus.tools.skills_tool import _iter_skills

        skills = [{"name": s["name"], "description": s["description"]} for s in _iter_skills()]
        return json.dumps({"skills": skills})

    async def set_output_mode(data) -> str:
        mode = (json.loads(data.payload or "{}").get("mode") or "voice").lower()
        if mode not in ("voice", "text"):
            return json.dumps({"ok": False, "code": "invalid_mode"})
        return await finish(runtime.interaction.set_mode(mode))

    async def set_bridge(data) -> str:
        payload = json.loads(data.payload or "{}")
        if voice is None:
            code = "no_session"
        else:
            if payload.get("participant"):  # several `acp` hosts: the client picks one
                voice.host = str(payload["participant"])
            active = payload.get("active", True)
            code = await (
                voice.bridge_enter(payload.get("session"), fresh=True)
                if active
                else voice.bridge_exit()
            )
            if active and code != "no_session":  # by hand it may be asleep: the next words count
                voice.queue.voice.wake()
        return json.dumps({"ok": code != "no_session", "code": code})

    async def set_dictation(data) -> str:
        if json.loads(data.payload or "{}").get("active"):
            runtime.agent.dictation, runtime.agent.dictation_by = True, data.caller_identity
            return json.dumps({"ok": True, "code": "dictation_on"})
        reply = {"ok": True, "code": "dictation_off"}
        stt = _end_dictation(runtime)
        if stt is not None:  # Eurus already listens; only this reply waits for the last phrase
            reply["phrases"] = await stt.dictated_tail()
        return json.dumps(reply, ensure_ascii=False)

    async def set_awake(data) -> str:
        wake = runtime.wake
        if wake is None:  # no wake word model: always awake, nothing to toggle
            return json.dumps({"ok": False, "awake": True})
        wake.set_awake(bool(json.loads(data.payload or "{}").get("awake")))
        from loguru import logger

        logger.info("Wake | setAwake del cliente | awake={}", wake.awake)
        return json.dumps({"ok": True, "awake": wake.awake})

    async def get_agent_config(data) -> str:
        offset = json.loads(data.payload or "{}").get("offset", 0)
        try:
            return json.dumps(config.get(offset))
        except ConfigurationError as exc:
            return json.dumps({"ok": False, "error": "invalid", "setting": "", "message": str(exc)})

    async def set_agent_config(data) -> str:
        changes = json.loads(data.payload or "{}").get("changes")
        try:
            return json.dumps(config.set(changes))
        except ConfigurationError as exc:
            return json.dumps({"ok": False, "error": "invalid", "setting": "", "message": str(exc)})

    async def tool_set(data) -> str:
        # The client's tool list («Contexto en vivo»): switch one tool on or off, or with
        # `direct` publish it always or leave it to tool search (`tool_search.core`, saved in
        # the overrides like Settings; its live applier rebuilds). `names` (a whole group)
        # instead of `name`: one rebuild for all.
        payload = json.loads(data.payload or "{}")
        names = payload.get("names") or [payload.get("name")]
        if "direct" in payload:
            core = list(runtime.agent.search.options["core"])
            wanted = [str(n) for n in names]
            if payload["direct"]:
                core += [n for n in wanted if n not in core]
            else:
                core = [n for n in core if n not in wanted]
            reply = config.set({"tool_search.core": core})
            return json.dumps({"ok": reply.get("ok", False), "names": wanted, "core": core})
        done = await runtime.agent.set_tools([str(n) for n in names], bool(payload.get("enabled")))
        return json.dumps({"ok": bool(done), "code": "set" if done else "not_found", "names": done})

    async def tool_groups(data) -> str:
        # The user's groups of tools: no `op` reads them; a change is saved, recorded and sent
        # to the client's views (`TOOL_GROUPS`).
        from eurus.agent import tool_groups as groups

        change = json.loads(data.payload or "{}")
        if not change.get("op"):
            return json.dumps({"ok": True, "groups": groups.load(), "history": groups.history()})
        state, ok = groups.apply(change)
        view = getattr(runtime, "context_view", None)
        if ok and view is not None:
            await view.groups_changed()
        return json.dumps({"ok": ok, "groups": state})

    async def skill_set(data) -> str:
        # The client's skill list («Contexto en vivo»): an off skill leaves the index.
        from eurus.tools.skills_tool import set_skill

        payload = json.loads(data.payload or "{}")
        name, enabled = str(payload.get("name")), bool(payload.get("enabled"))
        ok = set_skill(name, enabled)
        if ok:
            await runtime.agent.rebuild()
            view = getattr(runtime, "context_view", None)
            if view is not None:
                await view.skills_changed("SKILL_ON" if enabled else "SKILL_OFF", name)
        return json.dumps({"ok": ok, "code": "set" if ok else "not_found"})

    async def client_timing(data) -> str:
        """How long data took to reach the screen side (docs/observability.md, "Datos"): events
        by `sentAt`, RPC round trips timed by the client. One log line each, no content."""
        from loguru import logger

        for kind, ms in list(json.loads(data.payload or "{}").get("samples") or [])[:200]:
            if isinstance(ms, int | float):
                logger.info("Data latency | kind={} ms={:.0f}", str(kind)[:40], ms)
        return "{}"

    participant.register_rpc_method("clientTiming", client_timing)
    participant.register_rpc_method("toolSet", tool_set)
    participant.register_rpc_method("toolGroups", tool_groups)
    participant.register_rpc_method("skillSet", skill_set)
    participant.register_rpc_method("getAgentConfig", get_agent_config)
    participant.register_rpc_method("setAgentConfig", set_agent_config)
    participant.register_rpc_method("resetContext", reset_context)
    participant.register_rpc_method("skillList", skill_list)
    participant.register_rpc_method("setOutputMode", set_output_mode)
    participant.register_rpc_method("setBridge", set_bridge)
    participant.register_rpc_method("setDictation", set_dictation)
    participant.register_rpc_method("setAwake", set_awake)
