import asyncio
import contextlib
import fnmatch
import json
import os
import time
from collections.abc import Callable
from typing import Literal

from livekit.agents import Agent, RunContext, StopResponse, function_tool, llm

from eurus.adapters.livekit.speech_stream import unwritten, without_sources
from eurus.adapters.observability.logging import logger
from eurus.agent import dataset, live
from eurus.agent.contexts import (
    DEFAULT_EXCLUDE,
    ENABLEABLE,
    LOADED,
    Context,
    ContextRegistry,
    default_contexts,
)
from eurus.agent.guest import GuestAgent
from eurus.agent.prompts import (
    GUIDANCE_BY_TOOL,
    PROJECTS_LIST_NOTE,
    build_instructions,
    build_prompt,
)
from eurus.agent.tool_search import (
    ATTACHED,
    FIND_MIN,
    META_TOOLS,
    ToolSearch,
    calls_open,
    index_told,
    strip_old_tool_calls,
    with_running_calls,
)
from eurus.agent.windows import WindowState
from eurus.application import event_types as ET
from eurus.application import settings_registry
from eurus.application.events import emit
from eurus.config import paths
from eurus.config.settings import files_options, tool_scripts_options, tool_search_options
from eurus.tools import projects_tool
from eurus.tools import terminal_tool as terminal_tools
from eurus.tools.acp_tool import RUNNING, acp_tools
from eurus.tools.files_tool import FileError, load_image, resolve_allowed
from eurus.tools.memory_search_tool import memory_search as _memory_search
from eurus.tools.memory_search_tool import open_index
from eurus.tools.memory_tool import add_note
from eurus.tools.memory_tool import memory as _memory_action
from eurus.tools.notes import Notes
from eurus.tools.pdf_comments_tool import (
    add_comment,
    delete_comment,
    export_comments,
    list_comments,
    reply,
    set_status,
)
from eurus.tools.reading_tool import ReadingError, Source, load_text
from eurus.tools.recall_tool import recall
from eurus.tools.settings_tool import settings as _settings_action
from eurus.tools.skills_tool import note_user_turn, skill_run, skill_view, skills_list
from eurus.tools.skills_tool import skill_manage as _skill_manage_action
from eurus.tools.specs_tool import focus_line
from eurus.tools.terminal_tool import terminal
from eurus.tools.time_tool import get_time
from eurus.tools.tool_scripts import ToolScripts
from eurus.tools.web_search_tool import web_search

NATIVE_TOOLS = frozenset(
    {
        "terminal",
        "terminal_open",
        "terminal_read",
        "terminal_manage",
        "web_search",
        "get_time",
        "script_run",
        "skill_run",
        "skill_view",
        "skills_list",
        "skill_manage",
        "skill_build",
    }
)


def _reading_tool(agent):
    """The `reading` tool as a standalone function tool: it exists only with a reader."""

    @function_tool()
    async def reading(
        context: RunContext,
        action: Literal["start", "pause", "continue", "stop", "status"],
        path: str | None = None,
        page: int | None = None,
    ) -> str:
        """
        Read a document aloud, literally, with the reading voice. The text never reaches you:
        every result is only name, size, progress and state. Text files are read from disk; a
        PDF must be open in the desktop viewer, which follows the reading on screen.

        Args:
            action: "start" to read `path`; "pause" to hold until asked to go on; "continue"
                after a pause; "stop" to end the reading; "status" for progress.
            path: Absolute or ~ path of the document (start).
            page: PDF only: page to start at. Omit to start at the page the user is on.
        """
        with agent.event_context().bind() if agent.event_context else contextlib.nullcontext():
            await emit(ET.TOOL_CALLED, {"tool": "reading", "action": action, "path": path})
            result = await agent._reading(action, path, page)
            await emit(ET.TOOL_RESULT, {"tool": "reading", "result": result})
            return result

    return reading


def _hand_over_tool(agent):
    """`hand_over`: it exists only with `guests` configured (docs/guests.md)."""

    @function_tool()
    async def hand_over(context: RunContext, guest: str, reason: str):
        """
        Hand the conversation to a guest agent: it answers from the next turn on, until it
        hands back. Say one short sentence before calling it.

        Args:
            guest: Name of the guest, as the guests guidance lists it.
            reason: What the user wants from it, in one sentence.
        """
        options = agent.guests.get(guest)
        if options is None:
            return f"error unknown-guest: valid: {', '.join(agent.guests)}"
        try:
            if guest not in agent.guest_llms and agent.guest_llm is not None:
                agent.guest_llms[guest] = await agent.guest_llm(guest, options["llm"])
        except Exception as exc:  # no key, no host: Eurus stays and says so
            logger.warning("Guest model not built | {} | {!r}", guest, exc)
            return f"error guest-unavailable: {exc}"
        model = agent.guest_llms.get(guest)
        return GuestAgent(guest, options, agent, model, reason), f"handed over to {guest}"

    return hand_over


def _wake_tools(agent):
    """`sleep` and `stay_silent`: they exist only while the asleep state applies."""

    @function_tool()
    async def sleep(context: RunContext) -> str:
        """
        Go back to sleep: stop attending until the user says your name again. Only when the
        user explicitly asks you to sleep or says goodbye. Sleep starts after your reply
        finishes playing: say at most a couple of words.
        """
        if agent.conversation is None:
            return "unavailable"
        agent.conversation.sleep_requested = True  # SessionRuntime sleeps after playout
        return "ok: you fall asleep when you finish speaking; say at most a couple of words"

    @function_tool()
    async def stay_silent(context: RunContext) -> None:
        """
        Say nothing this turn and stay awake. Call it alone, with no text, when the user is
        clearly talking to someone else and not to you.
        """
        if agent.wake is not None:
            agent.wake.turn_ignored()  # a turn for someone else does not keep Eurus awake
        raise StopResponse()

    return [sleep, stay_silent]


LIVE_TAG = "[Current state, added by Eurus; the user did not say it]"
CONTINUE_NOTE = "[continue: answer what is still pending; do not repeat what you already said]"


def end_with_user_turn(chat_ctx):
    """Newer models reject a request that ends with an assistant message (prefill). It happens
    when something spoken during a tool step (`session.say`, e.g. the resume filler) lands after
    the tool results; a short user note closes the turn instead."""
    last = next(
        (
            i
            for i in reversed(chat_ctx.items)
            if not (i.type == "message" and i.role == "system")
            and i.type in ("message", "function_call", "function_call_output")
        ),
        None,
    )
    if last is None or last.type != "message" or last.role != "assistant":
        return chat_ctx
    chat_ctx = chat_ctx.copy()
    chat_ctx.add_message(role="user", content=CONTINUE_NOTE)
    return chat_ctx


class EurusVoiceAgent(Agent):
    """
    Eurus voice agent — realtime mode (OpenAI Realtime).
    Tools se registran como function_tool en __init__ para que el modelo las vea.
    """

    dictation = False  # the client writes what the user says: transcribe, never answer
    dictation_by: str | None = None  # the client that turned it on: leaving turns it off
    dictation_end = 0.0  # when the last one ended (time.time())
    # Attachments copy the context, add to it and write it back: several arriving together
    # (images of one message) would each write over the others without this.
    _attach_lock: asyncio.Lock | None = None
    # Preemptive reply (SDK, before the end of turn): (message id, text, notes, started).
    _preflight: tuple[str, str, float] | None = None
    _noted: tuple[str | None, ...] = ()  # user message ids already through the turn hook
    preflight_lead: float | None = None  # seconds the last adopted-looking preflight ran early
    wake = None  # WakeState, set by enable_wake when the asleep state applies
    external = None  # ExternalVoice: an agent outside Eurus that may borrow the call
    card_orders = None  # CardOrders: simple spoken changes to the open card, without the brain
    resume_offer = None  # ResumeOffer while the startup offer to resume is open
    projects_dir = None  # project cards folder (None = the default); set by __init__
    active_project: str | None = None
    _project_stamp: tuple | None = None  # mtimes at the last build; None = not built yet
    on_turn = None  # (heard: bool) -> None per user turn; dropped = never reached the model

    def __init__(
        self,
        *,
        tts_provider: str | None = None,
        event_context=None,
        tools=None,
        files=None,
        reader=None,
        exclude=None,
        tool_scripts=None,
        projects_dir=None,
        notes: dict | None = None,
        only_tools=None,
        tool_search=None,
        embedder_factory=None,
        native_tools=False,
        guests: dict | None = None,
    ):
        self.event_context = event_context
        # What an `eurus-sources` block held; set by `tool_events`.
        self.on_sources: Callable[[str], None] | None = None
        # The run a notice of a routine comes from, for its bubble; set by `tool_events`.
        self.on_routine: Callable[[dict], None] | None = None
        self.guests = guests or {}  # the `guests` setting (docs/guests.md)
        self.guest_llm = None  # async (name, llm options) -> LLM, set by bootstrap
        self.guest_llms: dict = {}  # built at the first hand-over; SessionRuntime closes them
        self.native_tools = native_tools
        tool_search = tool_search or tool_search_options({})
        self.search = self._new_search(tool_search, embedder_factory)
        self.memory_index = open_index(embedder_factory, tool_search["embeddings_id"])
        self._indexing_notes: asyncio.Task | None = None
        self.notes = Notes(projects_dir, embedder_factory, tool_search["embeddings_id"], notes)
        self.search.on_ready = self._search_ready
        self._ready_task = None
        # Only these tools, whatever the contexts say (`pipeline.<llm_provider>.tools`): a small
        # local model trained on a few tools gets those and their guidance, not all ~100.
        self.only_tools = frozenset(only_tools) if only_tools else None
        # Tools the user switched off in the client; never published, whatever the contexts say.
        try:
            self.tools_off: set[str] = set(json.loads(paths.TOOLS_OFF_PATH.read_text()))
        except (OSError, ValueError, TypeError):
            self.tools_off = set()
        # Project cards (add-active-project-context): folder and the one card loaded, if any.
        self.projects_dir = projects_dir
        self.active_project: str | None = None
        # `tool_scripts` options (add-tool-scripts); `enabled` flips by voice (settings tool).
        self.tool_scripts = tool_scripts or tool_scripts_options({})
        self.files = files or files_options({})
        self.tts_provider = tts_provider
        # Reader of the reading tool, only with a local synthesizer; without it the tool
        # does not exist. `pdf_source` is set by the worker while a client has a PDF viewer.
        self.reader = reader
        self.pdf_source = None
        # Flags for build_instructions; the worker updates them as clients come and go.
        self.prompt_flags = {
            # Delegation guidance: the ACP host is part of Eurus; see docs/acp.md.
            "code_agents": True,
            "screen_share": False,
            "specs": False,  # a client with the Specs window (client_specs_* tools)
            "windows": False,  # a client that declared window types (WINDOWS_GUIDANCE)
            "native_tools": native_tools,
        }
        self.place = None  # dict from the client's `eurus.state.place`, set by the worker
        self.place_options = {**live.PLACE_OPTIONS}  # the `place` setting, set by the worker
        self.spec_focus = None  # dict from the client's `eurus.state.specs`, set by the worker
        self.client = None  # the manifest's `client` block, set by the worker
        self.windows = WindowState()  # the client's open windows (add-window-layer)
        self.live = {}  # more parts of the live state, by name (eurus.agent.live)
        self.live_take = {}  # parts handed over when asked for by name; else only counted
        self._live_seen: dict[str, int] = {}  # each part as the brain last knew it
        tools = list(tools or [])
        self.mcp_tools = list(tools)  # published after every other origin (D8)
        if reader is not None:
            tools.append(_reading_tool(self))
        if self.guests:
            tools.append(_hand_over_tool(self))
        tools.extend(acp_tools())  # code agents live in the core: Eurus's own (docs/acp.md)
        super().__init__(instructions="", tools=tools)
        self.base_tools = list(self.tools)
        self.client_tools: list = []  # set by the worker from the client manifest
        self.registry = ContextRegistry()  # which candidates are published; see contexts.py
        for context in default_contexts(DEFAULT_EXCLUDE if exclude is None else exclude):
            self.registry.register(context)
        self.scripts = ToolScripts(
            self.tool_scripts,
            tools=self.published,
            session=self._live_session,
            bind=self._bind_events,
            voice_llm=lambda: self.session.llm,
        )
        settings_registry.bind(
            "tool_scripts.enabled", self.tool_scripts["enabled"], self._apply_code_mode
        )
        self._warned_excluded: set[str] = set()
        self._warned_duplicate: set[str] = set()
        self._rebuild_lock = asyncio.Lock()
        self._announced: frozenset[str] = frozenset()  # active contexts last reported
        self._announced_off: frozenset[str] | None = None  # switched-off tools last reported
        self._announced_direct: tuple | None = None  # tool search on/off and its direct tools
        # Before the session starts nothing can be "updated": the initial list and prompt are
        # already the generals, so a console without client never sees a specific tool.
        base = [t for t in self.base_tools if self._gated(t)]
        names = self._resolve(t.id for t in base)
        self._tools = [t for t in base if t.id in names]
        self._instructions = build_instructions(
            compact=self.only_tools is not None,
            tts_provider=tts_provider,
            tool_names=names | {t.id for t in base},
            tool_scripts=self.tool_scripts["enabled"],
            tool_search=self.search.ready,
            projects_dir=self.projects_dir,
            guests=self.guests,
            **self.prompt_flags,
        )
        self._project_stamp = self._stamp()
        self._last_build: tuple[frozenset[str], str, frozenset[int]] | None = (
            frozenset(names),
            self._instructions,
            frozenset(id(t) for t in self._tools),
        )
        logger.info("EurusVoiceAgent init | instructions_chars={}", len(self._instructions))
        self.acp = None  # AcpVoice, set by acp_rpc.register when a client can host code agents
        self.flows = None  # FlowEngine, set by the worker: the flow tools
        self.tasks = None  # TaskEngine, set by the worker: the open tasks of the live state
        self.screen = None  # ScreenWatch, set by the worker; holds the last shared frame
        self.conversation = None  # ConversationState, set by SessionRuntime.start

    async def on_enter(self) -> None:
        if "memory_search" not in self.tools_off:
            self._indexing_notes = asyncio.create_task(self.notes.index_vault())

    async def on_exit(self) -> None:
        if self._indexing_notes is not None:
            self._indexing_notes.cancel()

    def _new_search(self, options: dict, embedder_factory) -> ToolSearch:
        # An ACP brain searches with its own tool search, not ours: the switch only says
        # whether it keeps every tool loaded or just the direct ones (`eager_tools`).
        self._defer = self.native_tools and bool(options.get("enabled"))
        if self.native_tools:
            options = {**options, "enabled": False}
        return ToolSearch(options, embedder_factory=embedder_factory)

    def eager_tools(self, names: set[str]) -> set[str] | None:
        """Of `names`, the tools an ACP brain keeps loaded with tool search on: the direct ones
        (`tool_search.core`) and those of the live contexts. None: all of them."""
        if not self._defer:
            return None
        return self.search.published(names, self.registry.contexts, self.registry.active)

    def _gated(self, tool) -> bool:
        if self.native_tools and tool.id in NATIVE_TOOLS:
            return False
        if tool.id in META_TOOLS:
            return self.search.ready
        return tool.id != "script_run" or self.tool_scripts["enabled"]

    def published(self) -> dict[str, object]:
        """The tools the model can reach now, by name: what the scripts' API exposes (D3).
        With tool search, the discoverable ones count too: `tool_call` reaches them."""
        candidates = self.candidates()
        names = self._resolve(candidates)
        out = {n: candidates[n] for n in names}
        if self.search.ready:
            out |= self._discoverable(candidates, names)
        return out

    def _resolve(self, candidates, searching: bool | None = None) -> set[str]:
        """The context registry's choice, narrowed to `only_tools` when set, and to the core
        and live-context tools when tool search is ready (or `searching`)."""
        names = self.registry.resolve(candidates) - self.tools_off
        if self.search.ready if searching is None else searching:
            names = self.search.published(names, self.registry.contexts, self.registry.active)
        return names & self.only_tools if self.only_tools is not None else names

    def _discoverable(self, candidates, names) -> dict[str, object]:
        registry = self.registry
        return self.search.discoverable(
            candidates, names, self.tools_off, registry.contexts, registry.active
        )

    async def load_tools(self, patterns: list[str], into: str = LOADED) -> list[str]:
        """Publish directly the reachable tools matching `patterns` (names or `fnmatch`
        patterns) through a transient context (`into`: `loaded`, or `skill:<name>` for a
        skill's `tools:`), until they are unloaded or the conversation resets. The current
        reply still has the old list: it goes on in a chained turn that sees them. Only with
        tool search ready (otherwise every tool is published already). Returns the names."""
        if not self.search.ready:
            return []
        reachable = self.published()  # not off, not locked (`admin`)
        tools = {n for n in reachable if any(fnmatch.fnmatchcase(n, p) for p in patterns)}
        tools -= META_TOOLS
        if not tools:
            return []
        old = self.registry.contexts.get(into)
        self.registry.register(
            Context(into, frozenset(tools) | (old.tools if old else frozenset()), transient=True)
        )
        self.registry.activate({into}, "tool_load")
        await self.rebuild()
        if self.conversation is not None:
            self.conversation.continue_requested = True
        return sorted(tools)

    async def unload_tools(self, names: list[str]) -> list[str]:
        """Withdraw loaded tools: names, patterns or `skill:<name>` (all of that skill's).
        They stay reachable through tool search. Returns what left."""
        removed: set[str] = set()
        for context in [c for c in self.registry.contexts.values() if c.transient]:
            if context.name in names:
                gone = set(context.tools)
            else:
                gone = {t for t in context.tools if any(fnmatch.fnmatchcase(t, p) for p in names)}
            removed |= gone
            context.tools = context.tools - gone
            if not context.tools:
                self.registry.unregister(context.name)
        if removed:
            await self.rebuild()
        return sorted(removed)

    @function_tool()
    async def tool_load(self, context: RunContext, names: list[str], unload: bool = False) -> str:
        """
        Load tools as your own functions, to call them directly instead of through tool_call:
        worth it for a found tool you will use several times. Unload them when the
        conversation leaves that task; they stay findable.

        Args:
            names: Tool names as tool_find listed them, or patterns like 'mcp_cua_driver_*';
                to unload a skill's tools, 'skill:<name>'.
            unload: true to unload instead of load.
        """
        if unload:
            gone = await self.unload_tools(names)
            return "unloaded: " + ", ".join(gone) if gone else "nothing loaded matches"
        tools = await self.load_tools(names)
        if not tools:
            return "no reachable tool matches (or tool search is off: they are all yours)"
        return "loaded: " + ", ".join(tools) + ". Continue the task with them."

    async def set_tool(self, name: str, enabled: bool) -> bool:
        """The client's switch of one tool: saved, and published or withdrawn at once. False
        for a name that is not a tool of this session."""
        return bool(await self.set_tools([name], enabled))

    async def set_tools(self, names: list[str], enabled: bool) -> list[str]:
        """Several at once (a whole group), one rebuild. Returns the names that are tools of
        this session; the others are ignored."""
        known = [n for n in names if n in self.candidates()]
        if not known:
            return []
        self.tools_off = self.tools_off - set(known) if enabled else self.tools_off | set(known)
        try:
            paths.TOOLS_OFF_PATH.parent.mkdir(parents=True, exist_ok=True)
            paths.TOOLS_OFF_PATH.write_text(json.dumps(sorted(self.tools_off)))
        except OSError as exc:
            logger.warning("Tools switched off not saved | {}", exc)
        await self.rebuild()
        return known

    def _live_session(self):
        try:
            return self.session
        except RuntimeError:  # not started (console before `start`, tests)
            return None

    def _bind_events(self):
        return self.event_context().bind() if self.event_context else contextlib.nullcontext()

    async def configure_tool_search(self, options: dict, embedder_factory=None) -> None:
        """Ajustes → «Búsqueda de tools» (`tool_search`, live): a new index with the new
        options, published in the same turn. A model already loaded is kept if unchanged."""
        old = self.search
        old.close()
        self.search = self._new_search(options, embedder_factory)
        self.search.keep_embedder(old)
        self.search.on_ready = self._search_ready
        await self.rebuild()

    def _search_ready(self) -> None:
        """The index is built (the model downloaded and loaded): publish the core tools."""
        self._ready_task = asyncio.get_running_loop().create_task(self.rebuild())

    async def _apply_code_mode(self, value: bool) -> None:
        """`settings(set, tool_scripts.enabled)`: publish or withdraw `script_run` and its
        guidance in the same turn."""
        self.tool_scripts["enabled"] = value
        await self.rebuild()

    def enable_wake(self, wake) -> None:
        """Gate turns on the wake state and publish `sleep`/`stay_silent` on the next rebuild."""
        self.wake = wake
        self.base_tools = [*self.base_tools, *_wake_tools(self)]

    def candidates(self) -> dict[str, object]:
        """Every tool that could be published, by name (add-window-layer D8): Eurus's own,
        `AcpVoice`'s, the clients' in connection order, then MCP. The first name wins and
        each collision is warned once."""
        acp = [*self.acp.tools, self.acp.skill_build_tool] if self.acp is not None else []
        mcp = {t.id for t in self.mcp_tools}
        own = [t for t in self.base_tools if t.id not in mcp]
        out: dict[str, object] = {}
        offer = [self.resume_offer.tool] if self.resume_offer is not None else []
        engine = getattr(self, "flows", None)
        flows = list(engine.tools) if engine is not None else []
        for tool in own + offer + acp + flows + self.client_tools + self.mcp_tools:
            if not self._gated(tool):
                continue
            if tool.id not in out:
                out[tool.id] = tool
            elif tool.id not in self._warned_duplicate:
                self._warned_duplicate.add(tool.id)
                logger.warning("Tool published once, later origin ignored | {}", tool.id)
        return out

    async def rebuild(self) -> None:
        """The only path that publishes instructions and tools: candidates go through the
        context registry, and nothing is sent when neither names nor instructions changed."""
        async with self._rebuild_lock:
            candidates = self.candidates()
            registry = self.registry
            names = self._resolve(candidates)
            active = frozenset(registry.active)
            excluded = set().union(
                *(registry.contexts[n].exclude for n in active if n in registry.contexts)
            )
            found = {}
            if self.search.enabled:  # the index follows the discoverable set, ready or not
                reachable = self._discoverable(candidates, self._resolve(candidates, True))
                self.search.refresh(reachable, registry.contexts)
                self.search.learn(self._voice_llm())
                found = reachable if self.search.ready else {}
                # A found tool brings its guidance in the per-request block, not the prompt.
                self.search.guidance = {
                    tool: text for tool, (_, text) in GUIDANCE_BY_TOOL.items() if tool in found
                }
                if "project" in self.search.guidance:
                    self.search.guidance["project"] += PROJECTS_LIST_NOTE
            instructions, blocks = build_prompt(
                compact=self.only_tools is not None,
                tts_provider=self.tts_provider,
                tool_names=names,  # found tools bring their guidance per request
                tool_scripts=self.tool_scripts["enabled"],
                tool_search=self.search.ready,
                projects_dir=self.projects_dir,
                guests=self.guests,
                active_project=self.active_project,
                contexts=active,
                excluded=excluded & set(candidates),
                client=self.client,
                client_contexts=[
                    (c.name, c.description)
                    for c in registry.contexts.values()
                    if c.owner is not None
                ],
                **self.prompt_flags,
            )
            if self.client_tools:  # the manifest is in: an excluded name nobody publishes
                for name in sorted(excluded - set(candidates) - self._warned_excluded):
                    self._warned_excluded.add(name)
                    logger.warning("tool_contexts.exclude names an unknown tool | {}", name)
            # Same names can hide new objects (a client that reconnects): compare both.
            objects = frozenset(id(candidates[n]) for n in names)
            build = (frozenset(names), instructions, objects)
            last = self._last_build
            published = last[0] if last is not None else frozenset()
            tools_added, tools_removed = build[0] - published, published - build[0]
            if last is None or last[1] != instructions:
                await self.update_instructions(instructions)
                await self._emit_prompt(instructions, blocks, registry.last_cause)
            if last is None or last[2] != objects:
                await self.update_tools([t for t in candidates.values() if t.id in names])
                logger.info(
                    "Tools published | added={} | removed={}",
                    sorted(tools_added),
                    sorted(tools_removed),
                )
            self._last_build = build
            self._project_stamp = self._stamp()
            off = frozenset(self.tools_off)
            direct = (self.search.enabled, self.search.core)
            if (
                active != self._announced
                or tools_added
                or tools_removed
                or off != self._announced_off
                or direct != self._announced_direct
            ):
                self._announced_off = off
                self._announced_direct = direct
                payload = {
                    "active": sorted(active),
                    "search": self.search.enabled,  # tool search on: `direct` means something
                    # Every tool of the session for the client's list: published now (`on`),
                    # switched off by the user (`off`), always published with tool search
                    # (`direct`, `tool_search.core`; the rest is found per request), its MCP
                    # server (`server`, else null) and the contexts it waits for.
                    "tools": [
                        {
                            "name": n,
                            "on": n in names,
                            "off": n in off,
                            "direct": n in self.search.core,
                            "server": getattr(candidates[n], "mcp_server", None),
                            "contexts": sorted(
                                c.name for c in registry.contexts.values() if n in c.tools
                            ),
                        }
                        for n in sorted(candidates)
                    ],
                    "added": sorted(active - self._announced),
                    "removed": sorted(self._announced - active),
                    "tools_added": sorted(tools_added),
                    "tools_removed": sorted(tools_removed),
                    "cause": registry.last_cause,
                    "form": registry.client[0] if registry.client else None,
                    "os": registry.client[1] if registry.client else None,
                }
                self._announced = active
                bound = self.event_context().bind() if self.event_context else None
                with bound or contextlib.nullcontext():
                    await emit(ET.TOOL_CONTEXT, payload)

    async def _emit_prompt(self, text: str, blocks, cause) -> None:
        """PROMPT_BUILT: the published text and where each block of it starts and ends."""
        out, start = [], 0
        for b in blocks:
            end = start + len(b.text)
            out.append({**b._asdict(), "start": start, "end": end})
            del out[-1]["text"]
            start = end + 2  # the "\n\n" between blocks
        payload = {"text": text, "cause": cause, "blocks": out}
        with self.event_context().bind() if self.event_context else contextlib.nullcontext():
            await emit(ET.PROMPT_BUILT, payload)

    async def apply_pending(self) -> None:
        """Releases take effect here, at a turn change (design D7); one publication if any."""
        if await self.registry.apply_pending():
            await self.rebuild()

    @function_tool()
    async def tool_context(
        self,
        context: RunContext,
        action: Literal["list", "enable"],
        name: str | None = None,
    ) -> str:
        """
        Tool contexts: groups of tools that exist only while their context is active.
        `list` shows each context, its state and its tools; `enable` activates one so its
        tools become usable on the next turn, which starts by itself: say at most a few words.

        Args:
            action: "list" or "enable".
            name: Context to enable (`code`, `pdf`, `reading`, `admin`).
        """
        registry, present = self.registry, set(self.candidates())
        order = {n: i for i, n in enumerate(ENABLEABLE)}
        names = sorted(registry.contexts, key=lambda n: (order.get(n, len(order)), n))

        def tools_of(ctx) -> list[str]:
            return [t for t in sorted(ctx.tools) if t in present]

        if action == "list":
            lines = []
            for n in names:
                ctx = registry.contexts[n]
                state = "active" if n in registry.active else "inactive"
                line = f"{n} [{state}]: {', '.join(tools_of(ctx)) or '-'}"
                if ctx.exclude:
                    line += " | excluded while active: " + ", ".join(sorted(ctx.exclude))
                lines.append(line)
            return "\n".join(lines)
        if name not in registry.contexts:
            return f"error unknown-context: valid: {', '.join(names)}"
        if name in registry.active and name not in registry.pending:
            return f"unchanged {name}"
        registry.activate({name}, "tool_context")
        await self.rebuild()
        if self.conversation is not None:
            self.conversation.continue_requested = True
        tools = ", ".join(tools_of(registry.contexts[name])) or "no tools in this session"
        return (
            f"enabled {name}: {tools}. They are usable from the next turn, which starts by "
            "itself: say at most a few words now."
        )

    async def on_user_turn_completed(self, turn_ctx, new_message) -> None:
        """Voice bridge: a turn for the code agent skips the model; one for Eurus loses the name."""
        text = new_message.text_content or ""
        spoken = self._without_dictation(new_message)
        if self.dictation or (text and not spoken):
            self._turn_heard(False)
            raise StopResponse()  # the transcript already reached the client's input
        if spoken != text:  # the end of a dictation and the first words for Eurus
            text = spoken
            new_message.content = [text]
        if self.external is not None and self.external.takes(text):
            self._turn_heard(False)
            await self.external.heard(text)
            raise StopResponse()  # for the outside agent, asleep or awake
        wake, woke = self.wake, False
        if wake is not None:
            was_awake = wake.awake
            addressed = None  # asleep and named: a light model tells address from mention
            if not was_awake and wake.mentioned(text):
                if len(text.split()) == 1:  # "¡Eurus!" alone is a call, nothing to classify
                    addressed = True
                elif wake.classify is not None:
                    addressed = await wake.classify(text)
            if not wake.accepts_turn(text, addressed):
                self._turn_heard(False)
                raise StopResponse()  # asleep: neither the model nor the bridge hears it
            wake.user_turn()
            woke = not was_awake  # it called Eurus by name: the bridge does not take it
        note_user_turn()
        if self.card_orders is not None and await self.card_orders.takes(text, new_message):
            self._turn_heard(True)  # said to Eurus, and seen on screen: no reply
            raise StopResponse()
        await self.apply_pending()  # released contexts leave before this reply
        stamp = self._project_stamp  # general.md or the card edited on disk
        if stamp is not None and self._stamp() != stamp:
            await self.rebuild()
        if self.resume_offer is not None:
            await self.resume_offer.user_turn()
        if self.acp is not None and not woke:
            routed = await self.acp.route_turn(text)
            if routed is None:
                self._turn_heard(False)  # the agent's: the client does not show it as Eurus'
                raise StopResponse()
            if routed != text:
                new_message.content = [routed]
        self._turn_heard(True)
        # A preemptive reply with the same text is adopted; otherwise the SDK discards it.
        pre, self._preflight, self.preflight_lead = self._preflight, None, None
        if pre is not None and pre[1].strip() == text.strip():
            self.preflight_lead = time.monotonic() - pre[2]
            self._noted = (getattr(new_message, "id", None), pre[0])
        else:
            self._noted = (getattr(new_message, "id", None),)

    def _without_dictation(self, message, *, consume: bool = True) -> str:
        """What the turn says to Eurus: a dictation that just ended may share it."""
        text = message.text_content or ""
        try:
            stt = self.session.stt
        except (RuntimeError, AttributeError):  # not started
            stt = None
        if hasattr(stt, "for_eurus"):  # BacklogSTT knows which phrases were dictated
            return stt.for_eurus(text, consume=consume)
        started = (getattr(message, "metrics", None) or {}).get("started_speaking_at")
        return "" if started is not None and started < self.dictation_end else text

    def _turn_heard(self, heard: bool) -> None:
        if self.on_turn is not None:
            self.on_turn(heard)

    def transcription_node(self, text, model_settings):
        if unwritten.get():
            return None  # an agent speaks (outside one, or bridged): its words are not Eurus'
        # Here and not in the TTS: once per reply already authorised, and before it is saved.
        return super().transcription_node(without_sources(text, self._cited), model_settings)

    def _cited(self, block: str) -> None:
        if self.on_sources is not None:
            self.on_sources(block)

    async def llm_node(self, chat_ctx, tools, model_settings):
        """A preemptive reply (voice turn the hook has not seen yet) that would be dropped
        anyway (dictation, asleep and unnamed) never reaches the LLM. Turns carry nothing but
        what the user said: current state is read with tools when needed."""
        msg = next((m for m in reversed(chat_ctx.items) if m.type == "message"), None)
        if (
            msg is not None
            and msg.role == "user"
            and msg.transcript_confidence is not None  # voice: text turns come without it
            and msg.id not in self._noted
        ):
            text = msg.text_content or ""
            wake = self.wake
            if self.external is not None and self.external.takes(text):
                return
            if self.dictation or self._without_dictation(msg, consume=False) != text:
                return
            if wake is not None and not wake.awake and not wake.mentioned(text):
                return
            if self._preflight is None or self._preflight[0] != msg.id:
                self._preflight = (msg.id, text, time.monotonic())
        # An agent as brain cannot drop what it already read: its batches wait for `tidy`.
        more = not self._renews() and not calls_open(chat_ctx.items)
        chat_ctx = end_with_user_turn(index_told(chat_ctx, more=more))
        if self.search.ready:  # the model looks for other tools itself, with tool_find
            chat_ctx = strip_old_tool_calls(chat_ctx)
        chat_ctx = with_running_calls(chat_ctx, list(RUNNING.values()))
        if not self._renews() and (state := self.live_state()):  # an ACP brain asks for it
            chat_ctx = chat_ctx.copy()
            chat_ctx.add_message(role="user", content=f"{LIVE_TAG}\n{state}")
        text, calls, done = [], [], False
        try:
            async for chunk in Agent.default.llm_node(self, chat_ctx, tools, model_settings):
                delta = chunk if isinstance(chunk, str) else getattr(chunk, "delta", None)
                if isinstance(delta, str):
                    text.append(delta)
                elif delta is not None:
                    text.append(delta.content or "")
                    calls.extend(delta.tool_calls or [])
                yield chunk
            done = True
        finally:  # also when the reply is interrupted: the generator is closed mid-stream
            if text or calls:
                dataset.record(chat_ctx, tools, "".join(text), calls, interrupted=not done)

    def _voice_llm(self):
        try:
            return self.session.llm
        except RuntimeError:  # not started (console before `start`, tests)
            return None

    def live_state(self) -> str:
        """How things are now: one block per request, never kept in the history."""
        sessions = self.acp.live_state() if self.acp is not None else ""
        return "\n".join(filter(None, [sessions, *self._place_lines()]))

    def _renews(self):
        """The voice model's `renew`: only a brain that keeps its own history (ACP) has it."""
        return getattr(self._voice_llm(), "renew", None)

    async def tidy(self) -> None:
        """In a silence: what was already told leaves an ACP brain's session, in batches."""
        renew = self._renews()
        if renew is None or not self._voice_llm().idle or calls_open(self.chat_ctx.items):
            return
        await renew(index_told(self.chat_ctx).items)

    @function_tool()
    async def tool_call(self, context: RunContext, name: str, arguments: dict | None = None) -> str:
        """
        Run a tool that tool_find returned, with its arguments. Same result as calling the
        tool directly.

        Args:
            name: The tool name exactly as listed, e.g. 'client_canvas_write'.
            arguments: The tool's arguments as a JSON object; {} when it takes none.
        """
        with self._bind_events():
            return await self.search.call(
                name,
                arguments or {},
                session=self._live_session,
                bind=self._bind_events,
                published=self.published(),
            )

    @function_tool()
    async def tool_find(self, context: RunContext, query: str, count: int = 5) -> str:
        """
        Find a tool, skill or flow for a task your own tools cannot do. Only when the user
        asks for an action you have no tool for; never for conversation. Describe the action
        in a few words; returns the best matches with their arguments, to run with tool_call.

        Args:
            query: What you need to do, e.g. 'mover una ventana a la esquina'.
            count: How many tools the task needs; raise it for a task of many tools.
        """
        # ponytail: at least 5. Haiku asked for 1 in 124 of 129 searches; agent eval
        # (2026-12-21) right tool chosen: own count 71.5 %, 3 → 86 %, 5 and 8 → 95.6 %.
        return await self.search.find(query, self.registry.active, max(FIND_MIN, count))

    async def _reading(self, action: str, path: str | None, page: int | None) -> str:
        reader = self.reader
        try:
            if action == "start":
                if not path:
                    raise ReadingError("a path is required")
                roots = self.files["roots"]
                if path.lower().endswith(".pdf"):
                    if self.pdf_source is None:
                        raise ReadingError(
                            "a PDF is read through the desktop viewer and no client with a "
                            "viewer is connected"
                        )
                    try:
                        resolve_allowed(path, roots)
                    except FileError as exc:
                        raise ReadingError(str(exc)) from None
                    # The viewer knows the window by the path it was opened with.
                    source = await self.pdf_source(os.path.abspath(os.path.expanduser(path)), page)
                else:
                    name, text = await asyncio.to_thread(load_text, path, reader.opts, roots)
                    source = Source(name, text)
                status = await reader.start(source)
                return (
                    f"{status}. Announce it in one short sentence; the tool reads it aloud by "
                    "itself once you finish speaking."
                )
            if action == "pause":
                return f"{await reader.pause()}. It waits until the user asks to go on."
            if action == "continue":
                if reader.state == "interrupted":
                    return f"{reader.status()}. It resumes by itself when this turn ends."
                return f"{await reader.continue_()}. Say at most a few words."
            if action == "stop":
                return await reader.stop()
            return reader.status()
        except ReadingError as exc:
            return f"cannot read that: {exc}"

    async def _attach(self, image, *, source: str = "screen", **image_kwargs) -> None:
        """Put one image in the model context; the model sees it on its next step."""
        async with self._attaching():
            ctx = self.chat_ctx.copy()
            ctx.add_message(
                role="user",
                content=["Here is the image.", llm.ImageContent(image=image, **image_kwargs)],
                extra={ATTACHED: True},  # not a new user turn: the turn keeps its tool calls
            )
            await self.update_chat_ctx(ctx)
        # origin and size only, never the pixels
        size = (
            len(image.partition(",")[2]) * 3 // 4
            if isinstance(image, str) and image.startswith("data:")
            else None
        )
        await self._emit_attached({"kind": "image", "source": source, "bytes": size})

    def _attaching(self) -> asyncio.Lock:
        if self._attach_lock is None:
            self._attach_lock = asyncio.Lock()
        return self._attach_lock

    async def _emit_attached(self, payload: dict) -> None:
        with self.event_context().bind() if self.event_context else contextlib.nullcontext():
            await emit(ET.CONTEXT_ATTACHED, payload)

    async def note(self, line: str) -> None:
        """A silent line in the history, not a user turn: the brain reads it with the next one."""
        async with self._attaching():
            ctx = self.chat_ctx.copy()
            ctx.add_message(role="user", content=[line], extra={ATTACHED: True})
            await self.update_chat_ctx(ctx)

    async def attach_names(self, names: list[str]) -> None:
        """Note the files attached to the next typed message, apart from its text."""
        async with self._attaching():
            ctx = self.chat_ctx.copy()
            ctx.add_message(
                role="user", content=[f"[adjuntos: {', '.join(names)}]"], extra={ATTACHED: True}
            )
            await self.update_chat_ctx(ctx)
        for name in names:
            await self._emit_attached({"kind": "file", "source": name})

    @function_tool()
    async def look_at_screen(self, context: RunContext, path: str | None = None) -> str:
        """
        Look at the user's shared screen, or at a local image file when `path` is given.
        Use without `path` when the answer depends on what the user has in front, without
        waiting to be told to look; it refuses over a private app, and when the screen is not
        shared and the place line does not say `looking allowed: yes`.
        Use with `path` for an image on the computer (PNG, JPEG, WebP, GIF), whether the user
        names it or you found it with another tool. Documents such as PDF are not images:
        use the client PDF viewer if there is one, otherwise a code agent. Attaches the
        image so you can answer from it.

        Args:
            path: Optional absolute or ~ path of a local image. Omit it to look at the screen.
        """
        with self.event_context().bind() if self.event_context else contextlib.nullcontext():
            await emit(ET.TOOL_CALLED, {"tool": "look_at_screen", "path": path})
            if path:
                result = await self._look_at_file(path)
            else:
                frame = self.screen.frame if self.screen is not None else None
                refusal = live.look_refusal(self.place, self.place_options, frame is not None)
                if refusal:
                    result = refusal
                elif frame is None:
                    result = (
                        "screen not shared: look with the Mac control tools if you have them "
                        "(`list_windows`, then the front window's state or a capture); "
                        "otherwise tell the user you cannot see their screen"
                    )
                else:
                    await self._attach(frame, inference_width=self.screen.width)
                    result = "frame attached: answer from the screenshot in one or two sentences"
            await emit(ET.TOOL_RESULT, {"tool": "look_at_screen", "result": result})
            return result

    async def _look_at_file(self, path: str) -> str:
        try:
            image = await asyncio.to_thread(load_image, path, self.files)
        except FileError as exc:
            return f"cannot look at that file: {exc}"
        await self._attach(image.data_url, source=image.name)
        note = ", downscaled" if image.resized else ""
        return (
            f"image attached: {image.name} {image.width}x{image.height}{note}. "
            "Answer from it in one or two sentences."
        )

    @function_tool()
    async def pdf_comments(
        self,
        context: RunContext,
        action: Literal["add", "list", "reply", "set_status", "delete", "export"],
        path: str,
        page: int | None = None,
        anchor: str | None = None,
        kind: Literal["comment", "correction"] = "comment",
        text: str | None = None,
        proposal: str | None = None,
        author: Literal["user", "assistant"] = "user",
        id: str | None = None,
        status: Literal["open", "applied", "resolved"] | None = None,
        to: str | None = None,
        overwrite: bool = False,
    ) -> str:
        """
        Comments and corrections on a PDF, kept in `<name>.comments.json` next to it and shown
        in the desktop viewer. Never edits the PDF itself.

        Args:
            action: "add", "list", "reply", "set_status", "delete" or "export".
            path: Absolute path of the PDF.
            page: Page of the anchor (add); take it from `selection.page` when there is one.
            anchor: JSON anchor (add): `selection.anchor` from the editor context as given, or
                {"type":"image","index":N} or {"type":"text","quote":"…"} or
                {"type":"region","text":"…"}.
            kind: "comment", or "correction" when there is a proposed change (add).
            text: The comment or reply text (add, reply).
            proposal: What the passage should say, or the change to make (correction).
            author: "user" when writing the user's words, "assistant" for your own proposals.
            id: Comment id such as "c3" (reply, set_status, delete).
            status: New status (set_status); filter (list).
            to: Absolute path of the .md report to create (export).
            overwrite: Replace an existing destination, only if the user said so (export).
        """
        with self.event_context().bind() if self.event_context else contextlib.nullcontext():
            await emit(ET.TOOL_CALLED, {"tool": "pdf_comments", "action": action})
            roots = self.files["roots"]
            try:
                if action == "add":
                    result = await asyncio.to_thread(
                        add_comment,
                        path,
                        page or 0,
                        anchor or "",
                        kind,
                        text or "",
                        proposal or "",
                        author,
                        roots,
                    )
                elif action == "list":
                    result = await asyncio.to_thread(list_comments, path, roots, status)
                elif action == "reply":
                    result = await asyncio.to_thread(
                        reply, path, id or "", text or "", author, roots
                    )
                elif action == "set_status":
                    result = await asyncio.to_thread(
                        set_status, path, id or "", status or "", roots
                    )
                elif action == "delete":
                    result = await asyncio.to_thread(delete_comment, path, id or "", roots)
                else:
                    result = await asyncio.to_thread(
                        export_comments, path, to or "", roots, overwrite
                    )
            except FileError as exc:
                result = f"cannot do that: {exc}"
            await emit(ET.TOOL_RESULT, {"tool": "pdf_comments", "result": result})
            return result

    @function_tool()
    async def new_conversation(self, context: RunContext) -> str:
        """
        Start a new conversation when the user explicitly asks to start over or forget this one.
        The reset runs after your reply finishes playing: answer with one short phrase.
        """
        if self.conversation is None:
            return "unavailable"
        self.conversation.reset_requested = True  # SessionRuntime resets after playout
        return "ok: the conversation clears when you finish speaking; say one short phrase"

    @function_tool()
    async def compact_conversation(self, context: RunContext) -> str:
        """
        Compact this conversation when the user asks for it: it goes on from a summary of what
        was said. It runs after your reply finishes playing: answer with one short phrase.
        """
        if self.conversation is None:
            return "unavailable"
        self.conversation.compact_requested = "voice"  # SessionRuntime compacts after playout
        return "ok: it is compacted when you finish speaking; say one short phrase"

    @function_tool()
    async def state(self, context: RunContext, part: str = "") -> str:
        """
        How things are right now, in a few lines: open code-agent sessions and what waits for
        the user's answer, open tasks, running flows, open windows and the app the user has in
        front. Call it before saying
        how something is or whether it exists, and before creating something that may already
        be there; never answer that from memory. An earlier answer is out of date.

        Args:
            part: Only one part: "sessions", "tasks", "flows", "windows", "place" or "notices"
                (what waits for a summary; reading it by name hands it over). Empty: all.
        """
        parts = self._live_parts()
        out = live.read(parts, part)
        for name, take in self.live_take.items():
            if (part or "").strip().lower() == name and name in out:
                await take()  # read to be told: it no longer waits
            elif name in out:
                out[name] = [f"{len(out[name])} waiting; read part {name} when the moment fits"]
        if out["ok"]:  # what it just read is no longer a change to tell
            live.changed({k: v for k, v in parts.items() if k in out}, self._live_seen)
        return json.dumps(out, ensure_ascii=False)

    def live_changes(self) -> str:
        """A few words when a part of the live state changed since the brain last knew it,
        never the state itself: "" when nothing did. Asking marks them as known."""
        parts = self._live_parts()
        names = live.changed(parts, self._live_seen)
        notes = []
        if "place" in names:  # one line: cheaper told than asked for
            names.remove("place")
            notes += [live.PLACE.format(line) for line in parts["place"]()]
        if "notices" in names:
            names.remove("notices")
            if waiting := len(parts["notices"]()):
                notes.append(live.NOTICES.format(waiting))
        if names:
            notes.append(live.CHANGED.format(", ".join(names)))
        return "\n".join(notes)

    def _live_parts(self) -> dict:
        """The readers of the live state, from what this session has."""
        acp, flows, tasks = self.acp, self.flows, self.tasks
        parts = {}
        if acp is not None:
            parts["sessions"] = lambda: acp.live_state().splitlines()
        if tasks is not None:
            parts["tasks"] = lambda: tasks.live(acp._listed if acp is not None else [])
        if flows is not None:
            parts["flows"] = flows.live
        parts["windows"] = lambda: live.window_lines(self.windows)
        if self._place_lines():
            parts["place"] = self._place_lines
        return {**parts, **self.live}

    def _place_lines(self) -> list[str]:
        return live.place_lines(self.place, self.place_options)

    @function_tool()
    async def specs_focus(self, context: RunContext) -> str:
        """
        What the user is looking at in the desktop Specs window right now (project, tree,
        change or spec, artifact, progress), or that nothing is in focus. Call it when the user
        says "this change", "this spec", "this task" or "what am I looking at".
        """
        focus = self.spec_focus
        if not focus:
            return "no focus: the Specs window is closed or shows nothing"
        keys = ("root", "project", "tree", "change", "spec", "artifact", "done", "total", "status")
        found = {k: focus[k] for k in keys if focus.get(k) not in (None, "")}
        return json.dumps({"line": focus_line(focus), **found}, ensure_ascii=False)

    @function_tool()
    async def get_time(self, context: RunContext) -> str:
        """Get the current date and time."""
        with self.event_context().bind() if self.event_context else contextlib.nullcontext():
            return await get_time(context)

    @function_tool()
    async def web_search(self, context: RunContext, query: str) -> str:
        """
        Search the web for up-to-date information.
        Summarize findings in 2-3 spoken sentences. Never read URLs aloud.

        Args:
            query: The search query.
        """
        with self.event_context().bind() if self.event_context else contextlib.nullcontext():
            return await web_search(context, query)

    @function_tool()
    async def recall(
        self,
        context: RunContext,
        ref: str,
        pattern: str | None = None,
        start_line: int | None = None,
        end_line: int | None = None,
        offset: int = 0,
    ) -> str:
        """
        Read the full text of a long tool result cut to a preview ("[ref rN: ...]") or of
        something already told ("ref hN"), when you or the user need what is missing. Narrow
        with `pattern` (case-insensitive line filter) or a 1-based line range; a long answer is
        cut and says the `offset` to go on.

        Args:
            ref: The ref from the preview or the index, e.g. "r3" or "h12".
            pattern: Substring to keep only matching lines.
            start_line: First line to include.
            end_line: Last line to include.
            offset: Character to start from, as the cut note says.
        """
        return await recall(context, ref, pattern, start_line, end_line, offset)

    @function_tool()
    async def terminal(
        self, context: RunContext, command: str, terminal_id: str = "eurus", wait: int = 30
    ) -> str:
        """
        Run a shell command and get its output. It runs in one of your real terminals on the
        server, which every client can watch: yours ("eurus") by default, or any other by id
        ("eurus:<name>", "session:<panelId>"; see terminal_manage list). Waits until the command
        finishes or `wait` seconds pass; a command still running keeps going there.
        There is no blocklist: judge from the conversation before anything destructive.

        Args:
            command: The shell command to execute.
            terminal_id: Which terminal runs it. Default "eurus".
            wait: Seconds to wait for it to finish (1-120). Default 30.
        """
        with self.event_context().bind() if self.event_context else contextlib.nullcontext():
            return await terminal(context, command, terminal_id, wait)

    @function_tool()
    async def terminal_manage(
        self, context: RunContext, action: Literal["list", "close"], terminal_id: str = ""
    ) -> str:
        """
        Your terminals on the server. list: [{id, title, cwd, alive}]. close: end one, its
        shell and whatever runs in it stop and every client's view of it closes (to only hide
        it on a screen, close that client's window instead).

        Args:
            action: "list" or "close".
            terminal_id: For close, the terminal id from list.
        """
        if action == "list":
            return await terminal_tools.terminal_list()
        if not terminal_id:
            return "terminal_id is required to close a terminal."
        return await terminal_tools.terminal_close(terminal_id)

    @function_tool()
    async def terminal_open(
        self, context: RunContext, name: str = "", cwd: str = "", command: str = ""
    ) -> str:
        """
        Open (or reuse) a terminal and optionally start a command in it without waiting:
        servers, `tail -f` of logs, anything long. Returns {id}.

        Args:
            name: Named terminal "eurus:<name>" (a-z, 0-9, -), e.g. "tauri". Empty = yours.
            cwd: Starting folder of a new terminal (absolute or ~).
            command: Command typed into it, e.g. "pnpm tauri dev".
        """
        return await terminal_tools.terminal_open(name, cwd, command)

    @function_tool()
    async def terminal_read(self, context: RunContext, terminal_id: str, lines: int = 60) -> str:
        """
        Read the latest output of a terminal as plain text (any of them, also the ones the
        user opened or a session's).

        Args:
            terminal_id: Terminal id from terminal_manage list.
            lines: Last N lines (1-200). Default 60.
        """
        return await terminal_tools.terminal_read(terminal_id, lines)

    def _stamp(self) -> tuple:
        """`mtime` of general.md and the active card: an edit on disk shows in the next turn."""
        folder = projects_tool._dir(self.projects_dir)
        names = ["general", *([self.active_project] if self.active_project else [])]
        out = []
        for name in names:
            try:
                out.append(projects_tool.card_path(folder, name).stat().st_mtime_ns)
            except OSError:
                out.append(None)
        return tuple(out)

    @function_tool()
    async def project(
        self,
        context: RunContext,
        action: Literal["list", "activate", "deactivate", "create", "patch"],
        name: str = "",
        section: str = "",
        content: str = "",
        field: str = "",
        value: str = "",
    ) -> str:
        """
        Project and personal-goal cards (see <available_projects> and the project guidance).

        ACTIONS:
        - list: every card, closed ones too.
        - activate: load the card `name` (name or alias) as the active one.
        - deactivate: unload the active card.
        - create: name, field=tipo ('proyecto'|'personal'), value=estado, content=description.
        - patch: name ('general' too) + section (Ritmo, Metas, Contexto, Tareas, Materiales)
          with content (replaces the whole section), or field + value (frontmatter).

        Args:
            action: One of the actions above.
            name: Card name or alias.
            section: Section title for patch.
            content: New section body (patch) or description (create).
            field: Frontmatter field (patch) or tipo (create).
            value: New field value (patch) or estado (create).
        """
        with self.event_context().bind() if self.event_context else contextlib.nullcontext():
            return await self._project(action, name, section, content, field, value)

    async def _project(self, action, name, section, content, field, value) -> str:
        err, ok = projects_tool._error, projects_tool._ok
        out = None
        if action == "activate":
            status, found = projects_tool.find_card(name, self.projects_dir)
            if status == "ambiguous":
                return err("ambiguous", candidates=found)
            if found is None:
                folder = projects_tool._dir(self.projects_dir)
                return err("unknown_project", name=name, available=projects_tool._names(folder))
            self.active_project = found.name
            try:
                paths.ACTIVE_PROJECT_PATH.parent.mkdir(parents=True, exist_ok=True)
                paths.ACTIVE_PROJECT_PATH.write_text(found.name, encoding="utf-8")
            except OSError as exc:
                logger.warning("active_project not saved | {}", exc)
            out = ok(name=found.name, estado=found.meta["estado"])
            self.registry.evaluate("project", {"action": "activate"}, out, False)
            await self.rebuild()
            await self._emit_attached(
                {
                    "kind": "file",
                    "source": f"project:{found.name}",
                    "path": str(found.path),
                    "bytes": found.path.stat().st_size,
                }
            )
            return out
        if action == "deactivate":
            self.active_project = None
            paths.ACTIVE_PROJECT_PATH.unlink(missing_ok=True)
            out = ok(active=None)
            self.registry.evaluate("project", {"action": "deactivate"}, out, False)
            await self.rebuild()
            return out
        out = await projects_tool.project_action(
            action, name, section, content, field, value, projects_dir=self.projects_dir
        )
        if action in ("create", "patch") and json.loads(out).get("ok"):
            if name == self.active_project and field == "estado" and value.strip() == "cerrado":
                return await self._project("deactivate", name, "", "", "", "")
            await self.rebuild()
        return out

    @function_tool()
    async def memory(
        self,
        context: RunContext,
        action: Literal["add", "replace", "remove", "move", "review", "alias"],
        target: Literal["user", "memory", "archive", "vocabulary", "note"] = "archive",
        content: str = "",
        old_text: str | list[str] = "",
        to: Literal["user", "memory", "archive"] = "archive",
        title: str = "",
    ) -> str:
        """
        Save, update, remove or move a durable fact in persistent memory (rules: Memory guidance).
        Targets: 'archive' (the default: every fact; found with memory_search), 'user' and
        'memory' (always loaded and limited: only what almost any conversation needs, merged
        into the entry on the same subject with 'replace'), 'vocabulary' (one proper noun or
        jargon term, spelled exactly; speech recognition uses it from the next utterance), 'note'
        (a Markdown note of the user's, with `title`; only 'add' and 'alias'). Call with
        action+target only to list the entries; 'review' lists what could leave 'user' and
        'memory'.

        Args:
            action: 'add', 'replace', 'remove', 'move', 'review', or 'alias' (other names for a
                note that a search missed; only after the user's yes).
            target: 'archive', 'user', 'memory', 'vocabulary' or 'note'.
            content: New text of the whole entry. Required for 'add' and 'replace'. For 'alias',
                one per line, 3 at most; empty if the user said no.
            old_text: Substring identifying an existing entry; 'move' and 'remove' also take a
                list of them. Required except for 'add' and 'review'.
            to: Where 'move' takes the entry.
            title: Name of the new note, a few words to find it by. For 'alias', its path.
        """
        with self.event_context().bind() if self.event_context else contextlib.nullcontext():
            if target != "note":
                out = await _memory_action(context, action, target, content, old_text, to)
            elif action == "add":
                out = await add_note(self.notes.files, self.active_project, title, content)
            elif action == "alias":
                out = await self.notes.add_aliases(title, content)
            else:
                return (
                    "Notes are the user's: they change them. Only 'add' creates new ones, and "
                    "'alias' adds names to one with their yes."
                )
        await self.memory_index.refresh()
        await self.rebuild()
        return out

    @function_tool()
    async def memory_search(
        self,
        context: RunContext,
        query: str = "",
        since: str = "",
        until: str = "",
        conversation: str = "",
        where: Literal["", "memory", "notes"] = "",
        note: str = "",
    ) -> str:
        """
        Look back: search by meaning in the memory archive, in every past conversation and in the
        user's notes, following the links between them. Without `query`, the conversations (or the
        notes, with `where`) of a period.

        Args:
            query: What to look for, in a few words, e.g. 'el dominio de la peluquería'.
            since: First day: a date (2026-12-18) or how many days ago (14). Empty: any.
            until: Last day, the same way. Empty: today.
            conversation: Id of one conversation, to read it whole. The rest is ignored.
            where: 'memory' (archive and conversations) or 'notes'. Empty: both.
            note: Name of a note, to read it whole, or 'Name#Heading'. The rest is ignored.
        """
        return await _memory_search(
            self.memory_index, query, since, until, conversation, self.notes, where, note
        )

    @function_tool()
    async def settings(
        self,
        context: RunContext,
        action: Literal["list", "get", "set", "reset"],
        key: str = "",
        value: str = "",
        confirmed: bool = False,
    ) -> str:
        """
        Find, read or change any of Eurus's own settings by voice. The change is kept for the
        next sessions; the answer says whether it applied at once or needs a restart.

        Args:
            action: 'list' (no key: the sections; with a word in key: the settings that match,
                with their value), 'get' (value, type, limits), 'set', or 'reset' (back to the
                file's value).
            key: The setting's key, e.g. 'code_agents.auto_reply'; for 'list', a word to search.
            value: The new value for 'set': 'true'/'false', a number, a listed choice, text, or
                a comma-separated list (it replaces the whole list).
            confirmed: True only after the user said yes to a `needs_confirmation` answer.
        """
        config = getattr(self, "config", None)  # set by the worker; without one, the switches
        return await _settings_action(context, action, key, value, confirmed, config)

    @function_tool()
    async def routines(
        self,
        action: Literal["list", "save", "delete", "run"],
        name: str = "",
        instruction: str | None = None,
        servers: list[str] | None = None,
        project: str | None = None,
        level: Literal["read", "ask", "auto"] | None = None,
        at: list[str] | None = None,
        on_start: bool | None = None,
        enabled: bool | None = None,
        confirmed: bool = False,
    ) -> str:
        """
        See, create, change, pause, delete or run now the user's routines: what Eurus does by
        itself on a schedule with MCP servers, telling aloud only what matters. A routine also
        changes or sends things when its instruction asks for it.

        Args:
            action: 'list' (the routines, with their next run, and the servers and projects they
                can use),
                'save' (create, or change the one with that name: only the fields given),
                'delete' or 'run' (now).
            name: The routine's name, as 'list' gives it; for a new one, a short name.
            instruction: What to check or do and what deserves telling, in the user's own words:
                it may only do what they say, and to whom they name. Never add an action.
            servers: Ids of the MCP servers it uses, from 'list'. None are needed with a project.
            project: The project it belongs to, from 'list': it runs there. Empty for none.
            level: What it may do while it runs alone: 'read' (default: reads, changes no file);
                with a project, 'ask' (works in it and asks the user for each permission) or
                'auto' (works in it by itself).
            at: Times of day as 'HH:MM', 24 hours.
            on_start: Also check when the day starts.
            enabled: False pauses it without deleting it.
            confirmed: True only after the user said yes to a `needs_confirmation` answer.
        """
        engine = getattr(self, "routine_engine", None)  # set by the worker
        if engine is None:
            return "error unavailable: routines are not running in this session"
        fields = {
            "instruction": instruction,
            "servers": servers,
            "project": project,
            "level": level,
            "confirmed": confirmed,
            "at": at,
            "on_start": on_start,
            "enabled": enabled,
        }
        return json.dumps(await engine.by_voice(action, name, **fields), ensure_ascii=False)

    @function_tool()
    async def script_run(
        self,
        context: RunContext,
        purpose: str,
        code: str,
        language: Literal["python", "bash"] = "python",
        args: list[str] | None = None,
        timeout: int = 120,
        approved: bool = False,
    ) -> str:
        """
        Run a script you write when a task chains 3+ tool calls or needs filtering, crossing
        or summarizing results before you answer. The script calls your tools through the
        `eurus_tools` module (`eurus_tools.web_search(query="...")`, `eurus_tools.list()`);
        only what it prints comes back to you, so print just the final result. Python runs
        with `uv run --script` (declare dependencies in a PEP 723 header), bash with bash.
        A new script is reviewed by a safety judge first. Answers needs_approval with a
        reason (deny, judge_unavailable, reserved): fix the script or tell the user the
        reason, and only after their explicit yes in a later turn call again with
        approved=true. The code is shown in the Scripts window: never read it aloud, say in
        one sentence what you did.

        Args:
            purpose: One short sentence: what the script is for.
            code: The full script.
            language: 'python' or 'bash'.
            args: Arguments, passed literally.
            timeout: Seconds, default 120, max 600.
            approved: True only after the user said yes to a needs_approval.
        """
        with self._bind_events():
            return await self.scripts.script_run(purpose, code, language, args, timeout, approved)

    @function_tool()
    async def skills_list(self, context: RunContext) -> str:
        """List all available skills by name and description."""
        with self.event_context().bind() if self.event_context else contextlib.nullcontext():
            return await skills_list(context)

    @function_tool()
    async def skill_view(self, context: RunContext, skill_name: str, file_path: str = "") -> str:
        """
        Load the full content of a skill, plus the list of its supporting files
        (scripts/, references/, assets/). With `file_path`, read that file instead.

        Args:
            skill_name: The exact skill folder name (e.g. 'deploy-nginx').
            file_path: Optional supporting file, e.g. 'references/api.md'.
        """
        with self.event_context().bind() if self.event_context else contextlib.nullcontext():
            return await skill_view(context, skill_name, file_path)

    @function_tool()
    async def skill_run(
        self,
        context: RunContext,
        skill: str,
        script: str,
        args: list[str] | None = None,
        timeout: int = 120,
        approved: bool = False,
    ) -> str:
        """
        Run a script from a skill's scripts/ folder (`.py` via `uv run --script`, `.sh` via
        bash) inside the skill's folder. Returns the exit code and the output.
        If it answers needs_approval, show the code to the user with client_content_show
        (type "code"), explain it in a sentence, ask for their yes, and only after they
        answer call again with approved=true.

        Args:
            skill: The skill folder name.
            script: Script name inside scripts/ (e.g. 'convert.py').
            args: Arguments, passed literally.
            timeout: Seconds, default 120, max 600 (ask for more only for heavy installs).
            approved: True only after the user said yes to a needs_approval.
        """
        with self.event_context().bind() if self.event_context else contextlib.nullcontext():
            scripts = self.scripts if self.tool_scripts["enabled"] else None
            return await skill_run(context, skill, script, args, timeout, approved, scripts)

    @function_tool()
    async def skill_manage(
        self,
        context: RunContext,
        action: Literal["create", "edit", "patch", "delete", "write_file", "remove_file"],
        name: str,
        content: str = "",
        category: str = "",
        old_string: str = "",
        new_string: str = "",
        replace_all: bool = False,
        file_path: str = "",
    ) -> str:
        """
        Create, edit, patch, or delete a skill, or write/remove its supporting files.
        Skills are your procedural memory — reusable workflows (commands, steps,
        pitfalls) that survive across sessions.

        WHEN TO CREATE (confirm with user first):
        - A non-trivial multi-step task succeeded and is likely to recur
        - User taught you a specific workflow worth saving
        - You discovered an environment quirk worth capturing

        WHEN TO PATCH/EDIT:
        - You used a skill and hit something it didn't cover
        - Instructions are stale or missing steps

        ACTIONS:
        - create: new skill. Required: name, content (full SKILL.md). Optional: category.
        - edit:   full SKILL.md rewrite. Required: name, content. (skill_view first.)
        - patch:  targeted find/replace. Required: name, old_string, new_string.
        - delete: remove a skill. Required: name.
        - write_file / remove_file: file in scripts/, references/ or assets/ (file_path
          relative, e.g. scripts/convert.py; write_file also needs content).

        Scripts: use one instead of instructions for repeatable steps, calculations, file
        formats and APIs. Python scripts declare dependencies in a PEP 723 header
        (`# /// script` + `# dependencies = ["pypdf"]` + `# ///`). SKILL.md must say which
        script to run and with which arguments. Delegate writing scripts to `skill_build`;
        use write_file only for trivial ones (<30 lines, no dependencies) or when there is
        no code-agent client: first say what it does, show the code with client_content_show
        (type "code") and write only after the user's yes. Then test it with `skill_run`.

        SKILL.md must start with YAML frontmatter:
            ---
            name: skill-name
            description: One-line summary
            category: optional
            ---
            # Title
            ## When to use ...
            ## Steps ...

        Naming: lowercase, hyphens/underscores. Confirm with user before create/delete.

        Args:
            action: 'create', 'edit', 'patch', or 'delete'.
            name: Skill folder name.
            content: Full SKILL.md text. Required for 'create'/'edit'.
            category: Optional category subdirectory. Only used with 'create'.
            old_string: Text to find. Required for 'patch'.
            new_string: Replacement text. Required for 'patch' (empty = delete match).
            replace_all: Replace all matches instead of requiring a unique match.
            file_path: Supporting file path for 'write_file'/'remove_file'.
        """
        with self.event_context().bind() if self.event_context else contextlib.nullcontext():
            return await _skill_manage_action(
                context,
                action,
                name,
                content,
                category,
                old_string,
                new_string,
                replace_all,
                file_path,
            )
