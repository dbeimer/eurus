"""LiveKit event/lifetime adapter usable without any presentation or local devices."""

from __future__ import annotations

import asyncio
import json
from collections import deque
from typing import TYPE_CHECKING, Any

from livekit.agents.voice.io import AudioInput
from loguru import logger

from eurus.adapters.livekit import late_tools
from eurus.adapters.livekit.backend import LiveKitBackend
from eurus.adapters.livekit.conversation_context import compact
from eurus.adapters.livekit.resources import close_components
from eurus.adapters.livekit.response_audio import set_response_audio
from eurus.agent.contexts import ContextRegistry
from eurus.agent.tool_search import unwrap
from eurus.application import context_files, transcript
from eurus.application import event_types as ET
from eurus.application.conversation import AudioControl, InteractionController
from eurus.application.events import EventBus, EventContext, RuntimeEvent
from eurus.application.state import ConversationState

if TYPE_CHECKING:
    from livekit.agents import Agent, AgentSession

LIMIT_NOTICE = (
    "No puedo responder: el modelo de lenguaje alcanzó su límite de uso. "
    "Espere a que se restablezca o configure una API key."
)
FAILURE_NOTICE = "No pude responder: el modelo de lenguaje falló. Dígamelo otra vez."
CONTINUE_INSTRUCTIONS = (
    "The tools you just enabled or loaded are available now. Complete the user's pending "
    "request with them; if nothing is left to do, say nothing."
)
COMPACTED_INSTRUCTIONS = (
    "The conversation was just compacted: it goes on from its summary, now in your history. Tell "
    "the user it is done in a few words."
)
NOT_COMPACTED_INSTRUCTIONS = (
    "The conversation could not be compacted ({code}) and stays whole, as it was. Tell the user "
    "in one short sentence."
)
QUIET = 3.0  # seconds of silence before an ACP brain's session is renewed
# Keys of a result that only acknowledges an action (`acp_send` → {success, queued,
# session}). Anything else carries something for the user to hear.
ACK_KEYS = frozenset({"success", "ok", "queued", "session", "sessionId", "turnId", "windowId"})


def is_ack(output) -> bool:
    """A successful tool result with nothing to tell the user beyond "done"."""
    if getattr(output, "is_error", False):
        return False
    try:
        value = json.loads(output.output or "")
    except (TypeError, ValueError):
        return False
    return (
        isinstance(value, dict)
        and value.keys() <= ACK_KEYS
        and value.get("success", True) is not False
        and value.get("ok", True) is not False
    )


def gate_preemptive_generation() -> None:
    """Asleep, LiveKit's preemptive reply starts only for phrases naming Eurus; bridged, only
    for turns addressed to Eurus (the rest go to the code agent).

    By default every final transcript starts an LLM request before `on_user_turn_completed`
    filters it, so asleep chatter would reach the API. Awake, or with the name in the phrase
    (the classifier's ~0.9 s then overlaps the reply), it runs as usual. Idempotent.
    """
    from livekit.agents.voice.agent_activity import AgentActivity

    # ponytail: patches a private LiveKit hook (1.8.x); recheck on upgrade, or use a public
    # preemptive-generation filter if LiveKit adds one.
    original = AgentActivity.on_preemptive_generation
    if getattr(original, "_eurus_gated", False):
        return

    def gated(activity, info) -> None:
        external = getattr(activity._agent, "external", None)
        if external is not None and external.takes(info.new_transcript):
            logger.debug("Preemptive | voz externa: el turno es de otro agente")
            return
        acp = getattr(activity._agent, "acp", None)
        if acp is not None and acp.takes(info.new_transcript):
            logger.debug("Preemptive | modo directo: el turno es del agente, no sale a la API")
            return
        wake = getattr(activity._agent, "wake", None)
        orders = getattr(activity._agent, "card_orders", None)
        if orders is not None and (wake is None or wake.awake):
            orders.start(info.new_transcript)  # together with the reply: a doubt costs no time
        if wake is None or wake.awake:
            original(activity, info)
        elif wake.mentioned(info.new_transcript):
            logger.debug("Preemptive | dormido con nombre: se adelanta la respuesta")
            original(activity, info)
        else:
            logger.debug("Preemptive | dormido sin nombre: no sale a la API")

    gated._eurus_gated = True
    AgentActivity.on_preemptive_generation = gated


def drop_preemptive(agent) -> None:
    """Cancels the reply the SDK prepared for a turn that ends without one: `StopResponse` alone
    leaves it running, and an ACP brain would go on with it."""
    # ponytail: private LiveKit method (1.8.x), like the gate above; recheck on upgrade.
    activity = getattr(agent, "_activity", None)
    if cancel := getattr(activity, "_cancel_preemptive_generation", None):
        cancel()


class WakeAudioTee(AudioInput):
    """Hands every session frame on untouched and copies it to the wake detector's queue."""

    def __init__(self, source: AudioInput, queue: asyncio.Queue) -> None:
        super().__init__(label="WakeWordTee", source=source)
        self.queue = queue

    async def __anext__(self):
        frame = await self.source.__anext__()
        if self.queue.full():
            self.queue.get_nowait()  # drop the oldest: 80 ms less detection beats a late STT
        self.queue.put_nowait(frame)
        return frame


class SessionRuntime:
    def __init__(
        self,
        session: AgentSession,
        state: ConversationState | None = None,
        *,
        audio: AudioControl | None = None,
        stopped: asyncio.Event | None = None,
        mcp=None,
    ) -> None:
        self.session = session
        self.state = state if state is not None else ConversationState()
        self.stopped = stopped if stopped is not None else asyncio.Event()
        self.audio = audio
        self.mcp = mcp
        self.bus = EventBus(self.state.session_id)
        self._subscription = None
        self.interaction = InteractionController(
            self.state,
            LiveKitBackend(session, cancel_calls=mcp.cancel_pending if mcp else None),
            audio,
        )
        self._callbacks: list[tuple[str, Any]] = []
        self._event_tasks: set[asyncio.Task] = set()
        self._closed = False
        self.on_reset = None  # async hook run before a reset (worker: drop code-agent notices)
        self._chained = False  # one chained turn per user turn (design D6)
        # The model already spoke in the step whose tools are running: their reply is skipped
        # when they only acknowledge, or it says the same thing twice.
        self._spoke_in_step = False
        self.reader = None  # reading tool's Reader, set by bootstrap with a local TTS
        self.agent = None  # set by bootstrap and by start()
        self.context_view = None  # ContextView, set by bootstrap; the worker binds its client
        self._quiet: asyncio.TimerHandle | None = None  # `agent.tidy` if nobody speaks
        self.wake = None  # WakeState, set by attach_wake when the asleep state applies

    def attach_wake(self, wake, detector=None, maxsize: int = 50) -> None:
        """Tick the sleep timer and, with a detector, tee the session audio into it
        (docs/wake-word.md). Call after `start()`, once the room input exists."""
        self.wake = wake
        gate_preemptive_generation()
        if detector is not None:
            queue: asyncio.Queue = asyncio.Queue(maxsize)
            self.session.input.audio = WakeAudioTee(self.session.input.audio, queue)
            self._spawn(self._feed_detector(detector, queue))
        self._spawn(self._tick_wake())

    async def _feed_detector(self, detector, queue: asyncio.Queue) -> None:
        while True:
            frames = [await queue.get()]
            while not queue.empty():
                frames.append(queue.get_nowait())
            try:
                await asyncio.to_thread(lambda: [detector.feed(f) for f in frames])
            except Exception as exc:  # a bad frame must not end detection for the session
                logger.warning("Audio tee consumer failed on a frame | {}", exc)

    async def _tick_wake(self) -> None:
        while True:
            await asyncio.sleep(1)
            speaking = getattr(self.session, "user_state", "") == "speaking"
            self.wake.tick(self.state.state, speaking or bool(self.agent.dictation))

    def _reset_after_reply(self) -> None:
        """The model asked to start over and its reply ended: same path as the RPC."""
        self.state.reset_requested = False

        async def run() -> None:
            if self.on_reset is not None:
                await self.on_reset()
            self.interaction.launch("reset")  # failure blocks the view as with the key; no retry

        task = asyncio.create_task(run())
        self._event_tasks.add(task)
        task.add_done_callback(self._event_tasks.discard)

    def request_compact(self, by: str) -> None:
        """Compacts when Eurus is free: now, or once its reply finishes playing."""
        self.state.compact_requested = by
        if self.state.state == "listening":
            self._compact_after_reply()

    def _compact_after_reply(self) -> None:
        """Same compact as the client's `/compact`. If the user got ahead it waits for the next
        silence; if it fails the conversation stays as it was, and whoever asked is told."""
        state = self.state
        asked, state.compact_requested = state.compact_requested, ""
        conversation = state.conversation_id

        async def run() -> None:
            code = await compact(self)
            if state.conversation_id != conversation:
                return
            if code == "busy":
                state.compact_requested = state.compact_requested or asked
            elif asked == "voice" and code != "compacted":
                self.session.generate_reply(
                    instructions=NOT_COMPACTED_INSTRUCTIONS.format(code=code), tool_choice="none"
                )
            elif asked == "voice" and state.state == "listening":
                self.session.generate_reply(instructions=COMPACTED_INSTRUCTIONS, tool_choice="none")

        self._spawn(run())

    def _watch_quiet(self, listening: bool) -> None:
        """After `QUIET` seconds with nobody speaking, the agent tidies its history."""
        if self._quiet is not None:
            self._quiet.cancel()
            self._quiet = None
        tidy = getattr(self.agent, "tidy", None)
        if not listening or tidy is None:
            return

        async def run() -> None:
            state = self.state
            free = state.state == "listening" and not (state.transitioning or state.running_tools)
            if free and self.session.user_state != "speaking":
                await tidy()

        self._quiet = asyncio.get_running_loop().call_later(QUIET, lambda: self._spawn(run()))

    def _continue_after_reply(self) -> None:
        """`tool_context enable` or a skill with `tools:` ended its reply: one more turn with the
        new tools (D6)."""
        self.state.continue_requested = False
        if self._chained:
            return
        self._chained = True
        self.session.generate_reply(instructions=CONTINUE_INSTRUCTIONS)

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._event_tasks.add(task)
        task.add_done_callback(self._event_tasks.discard)

    def _emit(self, kind: str, payload: dict) -> None:
        if self._closed or self.state.discard_events:
            return
        self._spawn(self.bus.emit(kind, payload, conversation_id=self.state.conversation_id))

    async def _announce_failure(self, error) -> None:
        """Says why there was no reply. The session and its conversation stay: the user tries
        again, and only LiveKit closes it, after several failures in a row (`on_close`).

        ponytail: a fixed phrase, since the model that would word it is what failed; the orb
        or a sound instead when clients show an error state. The transcript reaches the UI
        through lk.transcription for free.
        """
        text = str(getattr(error, "error", error)).lower()
        notice = LIMIT_NOTICE if "limit" in text or "quota" in text else FAILURE_NOTICE
        try:
            handle = self.session.say(notice, allow_interruptions=False)
            await asyncio.wait_for(handle.wait_for_playout(), timeout=20)
        except Exception as exc:
            logger.warning("Failure notice not delivered | {}", exc)

    def _bind_events(self) -> None:
        state = self.state

        def on_state(event):
            logger.debug("State | {}", event.new_state)
            if not state.discard_events:
                state.state = event.new_state
                if event.new_state in ("thinking", "speaking"):
                    state.error = ""  # a new turn: the failure was the last one's
                if event.new_state in ("listening", "idle"):
                    state.assistant_partial = ""
                if event.new_state == "listening":
                    state.doing = ""  # a turn cut with a call pending says nothing more
                # Half duplex: the microphone closes while Eurus speaks so its own voice never
                # interrupts it; `m` re-enables it by hand to barge in. Listening restores it.
                # Room clients have echo cancellation and barge in natively; only the local
                # console (speakers feeding the microphone) needs the gate.
                if event.new_state == "speaking" and self.audio is not None:
                    state.mic_open = False
                    self.session.input.set_audio_enabled(False)
                elif event.new_state == "listening" and not state.transitioning:
                    state.mic_open = True
                    self.session.input.set_audio_enabled(
                        not state.muted and state.interaction_mode == "voice"
                    )
                registry = getattr(self.agent, "registry", None)
                if event.new_state == "listening" and isinstance(registry, ContextRegistry):
                    if registry.pending:
                        self._spawn(self.agent.apply_pending())
                if event.new_state == "listening" and state.sleep_requested:
                    state.sleep_requested = False  # the `sleep` tool's reply finished playing
                    if self.wake is not None:
                        self.wake.sleep_requested()
                if event.new_state == "listening" and state.reset_requested:
                    self._reset_after_reply()
                elif event.new_state == "listening" and state.compact_requested:
                    self._compact_after_reply()
                elif event.new_state == "listening" and state.continue_requested:
                    self._continue_after_reply()
                self._watch_quiet(event.new_state == "listening")
                if event.new_state in ("thinking", "speaking"):
                    self._emit(
                        ET.AGENT_THINKING if event.new_state == "thinking" else ET.AGENT_SPEAKING,
                        {"state": event.new_state},
                    )

        def on_transcript(event):
            if state.interaction_mode != "voice" or state.transitioning or state.discard_events:
                return
            state.partial = "" if event.is_final else event.transcript
            if event.is_final:
                self._emit(ET.USER_TRANSCRIPT, {"text": event.transcript})

        def on_message(event):
            if state.discard_events:
                return
            role = getattr(event.item, "role", None)
            if role in ("assistant", "user"):
                logger.info("{} | {}", role, event.item.text_content or "")
                e2e = (getattr(event.item, "metrics", None) or {}).get("e2e_latency")
                if role == "assistant" and e2e is not None:
                    # End of user speech to first audio; preflight = how early the preemptive
                    # reply started (- when the turn was generated after the end of turn).
                    lead = getattr(self.agent, "preflight_lead", None)
                    logger.info(
                        "Reply latency | e2e_ms={:.0f} preflight_ms={}",
                        e2e * 1000,
                        f"{lead * 1000:.0f}" if lead is not None else "-",
                    )
                state.message(role, event.item.text_content or "")
                if role == "assistant" and (acp := getattr(self.agent, "acp", None)):
                    acp.own_card(event.item.text_content or "")
                transcript.save(state.messages)
                if role == "user":
                    context_files.set_title(event.item.text_content or "")
                    state.partial = ""
                    self._chained = False
                context_files.message(role, event.item.text_content or "")
                # LiveKit adds a step's text before it reports the step's tools.
                self._spoke_in_step = role == "assistant" and bool(event.item.text_content)
                if role == "assistant" and event.item.text_content:
                    late_tools.spoken(self, event.item)

        def on_tools(event):
            spoke, self._spoke_in_step = self._spoke_in_step, False
            if (
                spoke
                and event.function_call_outputs
                and all(is_ack(o) for o in event.function_call_outputs)
            ):
                event.cancel_tool_reply()
            elif state.continue_requested and event.function_call_outputs:
                # New tools (a loaded skill's, an enabled context's): this step's tool list is
                # the old one, so the reply goes on in the chained turn that sees them.
                event.cancel_tool_reply()
            if state.discard_events:
                return
            try:
                late_tools.track(self, event)
            except Exception as exc:  # never break the tool handler over the late-result watch
                logger.warning("Late tool watch skipped | {!r}", exc)
            registry = getattr(self.agent, "registry", None)
            if not isinstance(registry, ContextRegistry):
                registry = None
            changed = False
            for call, output in zip(event.function_calls, event.function_call_outputs):
                if registry is not None:  # tool contexts: any call may activate or release
                    try:
                        arguments = json.loads(call.arguments or "{}")
                    except ValueError:
                        arguments = {}
                    if not isinstance(arguments, dict):
                        arguments = {}
                    name, arguments = unwrap(call.name, arguments)  # a found tool counts
                    changed |= registry.evaluate(name, arguments, output.output, output.is_error)
                result = (
                    {"status": "error" if output.is_error else "completed"}
                    if call.name.startswith("mcp_")
                    else output.output
                )
                logger.debug("Tool | {} → {}", call.name, result)
                state.activity.append(
                    RuntimeEvent(
                        "TOOL_RESULT",
                        {"tool": call.name, "result": result},
                        state.session_id,
                        state.conversation_id,
                    )
                )
            if changed:
                self._spawn(self.agent.rebuild())

        def on_error(event):
            logger.error("Session error | {}", event.error)
            if getattr(event.error, "recoverable", False):
                return
            state.assistant_partial = ""
            state.error = "Falló el modelo; la conversación sigue."
            state.state = "error"  # until the next state: the session is still open
            task = asyncio.create_task(self._announce_failure(event.error))
            self._event_tasks.add(task)
            task.add_done_callback(self._event_tasks.discard)

        def on_close(event):
            state.assistant_partial = ""
            logger.info("Session closed | {}", getattr(event, "reason", "unknown"))
            if getattr(event, "reason", None) == "error" or state.state == "error":
                state.state, state.error = "error", "Falló la sesión."
            else:
                state.state = "closed"
            self.interaction.closed = True
            self.stopped.set()

        def on_false_interruption(event):
            self._emit(ET.FALSE_INTERRUPTION, {})

        # ponytail: in-memory per-turn latency log; add-pipeline-metrics persists and aggregates.
        turns: dict[str, dict[str, float]] = {}
        logged: deque[str] = deque(maxlen=16)  # Later TTS segments must not relog a turn.

        def log_turn(speech_id: str) -> None:
            logged.append(speech_id)
            turn = turns.pop(speech_id, {})
            values = {
                key: f"{turn[key] * 1000:.0f}" if turn.get(key, -1) >= 0 else "-"
                for key in ("eou", "stt", "eot", "ttft", "ttfb")
            }
            providers = [
                getattr(getattr(self.session, part, None), "provider", None) or "-"
                for part in ("stt", "llm", "tts")
            ]
            logger.info(
                "Turn latency | speech={} eou_ms={} stt_ms={} eot_ms={} ttft_ms={} ttfb_ms={} "
                "cached_tokens={} stt={} llm={} tts={}",
                speech_id,
                *values.values(),
                turn.get("cached", "-"),
                *providers,
            )

        def on_metrics(event):
            metric = event.metrics
            speech_id = getattr(metric, "speech_id", None)
            kind = getattr(metric, "type", None)
            # Last call of the turn wins; it may arrive after the turn was logged.
            tokens = getattr(
                metric,
                "input_tokens" if kind == "realtime_model_metrics" else "prompt_tokens",
                None,
            )
            if kind in ("llm_metrics", "realtime_model_metrics") and tokens:
                self.state.context_tokens = tokens
                # Every model call, typed turns and tool steps too (the turn line is voice only).
                logger.info(
                    "LLM call | prompt_tokens={} cached={}",
                    tokens,
                    getattr(metric, "prompt_cached_tokens", "-"),
                )
            if not speech_id or speech_id in logged:
                return
            if kind == "eot_inference_metrics":
                turns.setdefault(speech_id, {}).setdefault("eot", metric.detection_delay)
                return
            if kind not in ("eou_metrics", "llm_metrics", "tts_metrics"):
                return
            if kind == "eou_metrics":
                for other in [other for other in turns if other != speech_id]:
                    log_turn(other)
                turns.setdefault(speech_id, {}).update(
                    eou=metric.end_of_utterance_delay, stt=metric.transcription_delay
                )
            elif kind == "llm_metrics":
                turn = turns.setdefault(speech_id, {})
                turn.setdefault("ttft", metric.ttft)
                cached = getattr(metric, "prompt_cached_tokens", None)
                if cached is not None:
                    turn.setdefault("cached", f"{cached}/{metric.prompt_tokens}")
            else:
                turns.setdefault(speech_id, {}).setdefault("ttfb", metric.ttfb)
                log_turn(speech_id)
            while len(turns) > 8:
                log_turn(next(iter(turns)))

        def on_tool_execution(event):
            # Which tools are running right now, for the client's status (`eurus.tool`).
            update = event.update
            if update.type == "tool_call_started":
                call = update.function_call
                try:
                    arguments = json.loads(call.arguments or "{}")
                except ValueError:
                    arguments = {}
                if not isinstance(arguments, dict):
                    arguments = {}
                # A found tool (`tool_call`) shows as itself.
                state.running_tools[call.call_id] = unwrap(call.name, arguments)[0]
            elif update.type == "tool_call_ended":
                state.running_tools.pop(update.call_id, None)

        for name, callback in (
            ("agent_state_changed", on_state),
            ("tool_execution_updated", on_tool_execution),
            ("user_input_transcribed", on_transcript),
            ("conversation_item_added", on_message),
            ("function_tools_executed", on_tools),
            ("error", on_error),
            ("close", on_close),
            ("agent_false_interruption", on_false_interruption),
            ("metrics_collected", on_metrics),
        ):
            self.session.on(name)(callback)
            self._callbacks.append((name, callback))

    async def start(self, agent: Agent, **options: Any) -> None:
        if self._closed or self._callbacks:
            raise RuntimeError("El runtime ya fue iniciado o cerrado")
        try:
            self._bind_events()
            self._subscription = self.bus.subscribe(self.state.on_event)
            self.agent = agent
            if hasattr(agent, "conversation"):
                agent.conversation = self.state
            llm = getattr(self.session, "llm", None)
            if hasattr(llm, "live_state") and hasattr(agent, "live_state"):
                llm.live_state = agent.live_state  # an ACP brain: only with a clean session
            if hasattr(llm, "live_changes") and hasattr(agent, "live_changes"):
                llm.live_changes = agent.live_changes  # a few words with the turn, if any
            if hasattr(llm, "eager_tools") and hasattr(agent, "eager_tools"):
                llm.eager_tools = agent.eager_tools
            if hasattr(agent, "event_context"):
                agent.event_context = lambda: EventContext(self.bus, self.state.conversation_id)
            if self.state.interaction_mode == "text":
                self.session.input.set_audio_enabled(False)
                set_response_audio(self.session, enabled=False)
            await self.session.start(agent=agent, **options)
        except BaseException:
            await self.aclose()
            raise

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._watch_quiet(False)
        self.stopped.set()
        try:
            if self.mcp is not None:
                await self.mcp.cancel_pending()
        finally:
            await self._close_session()

    async def _close_session(self) -> None:
        try:
            if self.reader is not None:
                await self.reader.stop()
            await self.interaction.aclose()
        finally:
            for task in tuple(self._event_tasks):
                task.cancel()
            await asyncio.gather(*self._event_tasks, return_exceptions=True)
            try:
                if self.audio is not None:
                    self.audio.close()
            finally:
                try:
                    await self.session.aclose()
                finally:
                    try:
                        resources = self.session.__dict__.get("_eurus_voice")
                        if resources is not None:
                            await resources.aclose()
                    finally:
                        try:
                            await close_components(
                                (
                                    *self.session.__dict__.get("_eurus_components", ()),
                                    # The guests' models (docs/guests.md), built on demand.
                                    *getattr(self.agent, "__dict__", {})
                                    .get("guest_llms", {})
                                    .values(),
                                )
                            )
                        finally:
                            await self.bus.aclose()
                            for name, callback in self._callbacks:
                                self.session.off(name, callback)
                            self._callbacks.clear()
