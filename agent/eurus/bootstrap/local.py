"""Build an owned runtime without importing or creating a presentation."""

from contextlib import asynccontextmanager


@asynccontextmanager
async def open_runtime(
    settings,
    *,
    state=None,
    audio_factory=None,
    stopped=None,
    mcp_servers=None,
    token_source=None,
):
    from livekit.agents.llm.tool_context import find_function_tools

    from eurus.adapters.livekit.factory import build_guest_llm, create_session
    from eurus.adapters.livekit.session import SessionRuntime
    from eurus.agent.agent import EurusVoiceAgent
    from eurus.application.state import ConversationState

    state = state if state is not None else ConversationState()
    state.context_window = settings.context_window
    from eurus.bootstrap.mcp import open_mcp

    pipeline = settings.data.get("pipeline", {})
    native = settings.engine == "pipeline" and pipeline.get("llm_provider") == "acp"
    servers = settings.mcp_servers if mcp_servers is None else mcp_servers
    if native:
        servers = tuple(s for s in servers if s.id != "filesystem")
    async with open_mcp(
        servers,
        direct=native,
        reserved_names={tool.id for tool in find_function_tools(EurusVoiceAgent)}
        | {"reading", "sleep", "stay_silent"},
        token_source=token_source,  # the app's OAuth tokens (adapters/livekit/oauth.py)
    ) as mcp:
        session = await create_session(
            settings.data, settings.engine, interaction=state.interaction_mode
        )
        if native:
            session.llm.mcp, session.llm.state = mcp, state
        runtime = None
        try:
            runtime = SessionRuntime(session, state, stopped=stopped, mcp=mcp)
            mailbox = settings.mailbox  # read by the proactive queue
            runtime.mailbox_defaults, runtime.focus_window = (
                mailbox["sources"],
                mailbox["focus_window"],
            )
            runtime.answer_wait = settings.data.get("conversation", {}).get(
                "answer_wait_seconds", 10
            )
            audio = None
            if audio_factory and state.interaction_mode == "text":
                from eurus.adapters.audio.local import DeferredLocalAudio

                audio = DeferredLocalAudio(session, audio_factory)
            else:
                audio = audio_factory(session) if audio_factory else None
            if audio is not None and state.muted:
                audio.toggle_mute()
            runtime.audio = runtime.interaction.audio = audio
            from eurus.adapters.observability.logging import record_event

            runtime.bus.subscribe(record_event)
            from eurus.application.events import EventContext

            mcp.event_context = lambda: EventContext(runtime.bus, state.conversation_id)
            for server_id, status in mcp.status.items():
                await runtime.bus.emit(
                    "TOOL_MCP",
                    {"server": server_id, "stage": "connect", "code": status},
                    conversation_id=state.conversation_id,
                )
            from eurus.config.settings import files_options, reading_options
            from eurus.tools.reading_tool import LOCAL_TTS, Reader

            tts_provider = settings.data.get("pipeline", {}).get("tts_provider")
            # The reading tool drives the loaded local engine; no other synthesizer has it.
            if settings.engine == "pipeline" and tts_provider in LOCAL_TTS:
                runtime.reader = Reader(
                    session,
                    reading_options(settings.data.get("reading", {})),
                    # The local console opens no audio device in text mode; a room always
                    # has the client's speakers.
                    can_play=lambda: runtime.audio is None or state.interaction_mode == "voice",
                )
            from eurus.config.settings import guests_options, tool_context_options
            from eurus.tools import web_search_tool

            web_search_tool.configure(settings.data.get("web_search"))
            from eurus.agent import dataset
            from eurus.config.settings import dataset_options

            dataset.configure(dataset_options(settings.data.get("dataset", {})))
            dataset.cleanup()  # days past `dataset.keep_days`; 0 touches nothing

            runtime.agent = EurusVoiceAgent(
                tts_provider=tts_provider,
                tools=mcp.tools,
                files=files_options(settings.data.get("files", {})),
                reader=runtime.reader,
                exclude=tool_context_options(settings.data.get("tool_contexts", {}))["exclude"],
                tool_scripts=settings.tool_scripts,
                tool_search=settings.tool_search,
                embedder_factory=_embedder_factory(settings.tool_search),
                projects_dir=settings.projects_dir,
                notes=settings.notes,
                cognee=settings.cognee,
                only_tools=_only_tools(settings.data.get("pipeline", {})),
                native_tools=native,
                guests=guests_options(settings.data.get("guests", {})),
            )
            runtime.agent.guest_llm = lambda name, options: build_guest_llm(
                name, options, pipeline, state.interaction_mode
            )
            _bind_switches(settings, runtime)
            contexts = getattr(runtime.agent.registry, "contexts", None)
            if runtime.reader is not None and isinstance(contexts, dict):
                contexts["pdf"].hold = reading_hold(runtime.reader)  # waits while reading (D7)
            # MCP servers with `context` publish only while it is active (docs/tool-contexts.md).
            for remote in mcp.catalog.values():
                context = mcp.configs[remote.server_id].context
                if context:
                    runtime.agent.registry.assign(context, {remote.published_name})
            from eurus.adapters.livekit.context_view import ContextView

            view = runtime.context_view = ContextView(runtime.bus)  # silent until a client is bound
            runtime.bus.subscribe(view.on_event)
            runtime.interaction.before_reset.append(view.reset)  # the reset line comes first
            runtime.interaction.before_reset.append(reset_contexts(runtime))
            from eurus.adapters.livekit import conversation_context

            conversation_context.attach(runtime)  # closes the conversation first
            yield runtime
        finally:
            if runtime is not None:
                await runtime.aclose()
            else:
                await session.aclose()


def _embedder_factory(options: dict):
    """The tool search embedder (docs/tool-search.md), built lazily in a thread."""
    from eurus.adapters import embeddings
    from eurus.config.paths import PROJECT_DIR

    return embeddings.factory(options, PROJECT_DIR)


def _bind_switches(settings, runtime) -> None:
    """Live value and hot `apply` of the voice switches this host owns (`tool_scripts.enabled`
    binds itself in the agent; `code_agents.auto_reply` binds in the worker, which has ACP)."""
    from eurus.application import settings_registry as registry
    from eurus.config.settings import reading_options

    reader = runtime.reader
    registry.bind("code_agents.auto_reply", settings.code_agents["auto_reply"])
    registry.bind(
        "reading.auto_resume",
        reading_options(settings.data.get("reading", {}))["auto_resume"],
        (lambda v: _set_opt(reader.opts, "auto_resume", v)) if reader is not None else None,
    )


async def _set_opt(opts: dict, key: str, value) -> None:
    opts[key] = value


def reading_hold(reader):
    """`pdf` stays while the reader is reading, paused or interrupted."""
    return lambda: reader.state in ("reading", "paused", "interrupted")


def reset_contexts(runtime):
    """The reset hook: every context leaves and one `rebuild()` publishes the generals."""

    async def hook() -> None:
        runtime.agent.registry.reset()
        runtime.agent.active_project = None  # storage/active_project stays: the guide offers it
        await runtime.agent.rebuild()

    return hook


def _only_tools(pipeline: dict) -> list[str] | None:
    """`pipeline.<llm_provider>.tools`: the only tools that provider's model sees (None = all)."""
    options = pipeline.get(pipeline.get("llm_provider", "openai"))
    return (options or {}).get("tools") if isinstance(options, dict) else None
