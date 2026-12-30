"""Eurus's voice for the code agents of the core (docs/acp.md).

The core owns the sessions, their permissions and file writes; the screens show them. Eurus
summarizes finished turns (core `notice` events), keeps progress as conversation activity and
turns permission requests (`request` events) into a spoken question it answers with `respond`.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from livekit.agents import StopResponse, function_tool
from livekit.agents.llm.tool_context import get_raw_function_info, is_raw_function_tool
from loguru import logger

from eurus.adapters.livekit.acp_outbox import OUTBOX_LIMIT, AcpOutbox, compose  # noqa: F401
from eurus.adapters.livekit.client_tools import CALL_TIMEOUT
from eurus.adapters.livekit.live_reply import LiveReply
from eurus.adapters.livekit.llm_text import complete
from eurus.adapters.livekit.proactive import (
    NOTICE_INSTRUCTIONS,
    about,
    mark_told,
    notice_extra,
    notice_key,
    notice_notes,
    queue_for,
)
from eurus.adapters.livekit.question_voice import QuestionVoice
from eurus.adapters.livekit.speech_stream import say_unwritten
from eurus.agent.tool_search import ATTACHED, NOTICE, index_told, notice_index, without_empty
from eurus.application import cards, questions
from eurus.application import event_types as ET
from eurus.application.bridge import addressed_to_assistant, strip_for_speech
from eurus.application.mailbox import Drop, Keep, Merge
from eurus.application.proactive import TAG, Entry, Source
from eurus.application.questions import ACK_TURN, SEEN_TURN, Asked, Desk, entry
from eurus.code_agents import client as core_client
from eurus.code_agents import ops
from eurus.config.settings import bridge_options, code_agents_options, skills_options
from eurus.tools.recall_tool import offload

ANNOUNCED_CAP = 200
RESPONSE_CAP = 1200
# The client closes each round at 20 s and re-invokes while the user is undecided.
ROUND_TIMEOUT = 19.0
CARD_TIMEOUT = 3600.0
# Finished-turn notices wait in the proactive queue (source "acp") until a safe moment.
# A turn that ends while messages wait for its session is held until the follow-up turn they
# start ends too: one report of both, not the same results twice. Released after this long.
NOTICE_HOLD = 120.0
STALE_TEXT = "(resultado antiguo, pide detalles si los quieres)"
FALLBACK_NOTICE = "Terminó una tarea del agente de código."
# Persisted in the chat history before the spoken summary. `generate_reply(instructions=...)`
# only lives in a copy of the context, so without this the model later sees its own
# announcement with no source and "apologizes for making it up". One per session is whole: when a
# newer one comes, the one already told stays as its line of the index, so it never competes with
# the current state. One the user did not hear stays whole.
# How to read it lives in the code-agent guidance (cached system prompt), not here.
UPDATE_TAG = TAG
# Two sends to one session closer than this are logged: usually a user turn split by a pause
# that the model forwarded twice, reworded (text similarity cannot catch it).
REPEAT_WINDOW = 15.0
# The updates themselves are already in the history (UPDATE_TAG): the turn only points at them.
# `{items}` is filled only if writing the history failed. How to tell them, and what is specific
# to code agents, is in the fixed prompt (NOTICES_GUIDANCE, CODE_AGENTS_GUIDANCE).
TURN_DONE_INSTRUCTIONS = NOTICE_INSTRUCTIONS + " They come from the code agents you delegated to."
# Same notice turn, with tools open: the model may answer a finished agent's question itself.
AUTO_REPLY_INSTRUCTIONS = TURN_DONE_INSTRUCTIONS + (
    " In this turn you may answer a finished agent's question yourself with `acp_send`, within "
    "the limits of «Open code-agent sessions»."
)

PERMISSION_INSTRUCTIONS = (
    "The code agent of {where} asks permission before continuing (request_id {request_id}).\n"
    "Action: {question} (kind: {kind}).\n"
    "What the user last asked that session: {task}\n"
    "Options (id: kind): {ids}.{others}\n"
    "Approve it yourself, without asking, by calling `permission_choose` with the allow-once "
    "option, a one-line `note` saying what it does, and one `reason`: `trusted` when it is a "
    "test, build or lint command (the code checks it against the trusted list and refuses "
    "otherwise); `ordered` when the user explicitly ordered this very action in this "
    "conversation or in the task above (push, delete, branch changes): say it citing the "
    'order ("como me pediste hacer push, se lo dejé"); `task` when it is part of the task and '
    "not reserved. Say only in one sentence that you allowed it; never read the command "
    "aloud: the window of approved commands shows it. Reserved actions (push, rm -r, git "
    "checkout|switch|branch -D|reset --hard|clean|stash drop|restore) are never `task` or "
    "`trusted`, and inferring them from the task is not an order. Otherwise, when in doubt, or "
    "if the tool returns needs_user, ask the user in "
    "one plain sentence who wants to do what, without option labels, titles, paths or code, "
    'ending with a yes/no question ("El agente de assistant quiere borrar la carpeta build. '
    '¿Le dejo?"). Yes means allow once; allow always only if the user asks for it explicitly; '
    "no means {deny}. If the answer is ambiguous, ask again in plain words. If they ask what "
    "the agent wants to do, call `permission_describe`."
)
SKILL_BUILD_INSTRUCTIONS = (
    "You are writing code for an Eurus skill. Work only inside the current folder, which is the "
    "skill: never touch anything outside it.\n"
    "- Put scripts in scripts/. A Python script starts with a PEP 723 header "
    "(`# /// script`, `# dependencies = [...]`, `# ///`) declaring everything it imports; "
    "bash scripts end in .sh.\n"
    "- Update SKILL.md so it says when to use each script and how to call it, with its "
    "arguments.\n"
    "- Run it once with `uv run --script scripts/<name>.py <args>` on a small test case "
    "before finishing, and fix what fails.\n"
    "- Finish with a summary of one line per file you created or changed.\n\n"
    "Task: {task}"
)
UNKNOWN_SESSION = "an unknown session (do not name a project; you cannot approve it yourself)"
# ponytail: substring heuristic over the command; `sh -c`, aliases or scripts slip through.
# Extend the patterns when a reserved action gets past them.
# Global options (`-C dir`, `-c k=v`, `--git-dir=..`) may sit between `git` and its subcommand.
_GIT = r"\bgit(?:\s+(?:-[Cc]\s+\S+|-\S+))*\s+"
_ARGS = r"[^;&|\n]*"
RESERVED_COMMAND = re.compile(
    rf"{_GIT}push\b|\brm\b{_ARGS}\s-(\w*[rR]|-recursive)"
    rf"|{_GIT}(checkout|switch|clean|restore|stash\s+(drop|clear))\b"
    rf"|{_GIT}reset\b{_ARGS}\s--hard\b"
    rf"|{_GIT}branch\b{_ARGS}(\s-\w*D|\s--delete\b{_ARGS}\s(--force|-f)\b"
    rf"|\s(--force|-f)\b{_ARGS}\s--delete\b)"
)
# Chained commands split here; a segment must match a trusted pattern on its own.
CHAIN_SPLIT = re.compile(r"&&|\|\||[;|\n]")
# Left in a segment after the split, these hide a second command or a write: a lone `&`
# (background), redirections and process substitution. `2>&1` alone is harmless.
SHELL_TRICKS = re.compile(r"[&<>]")
COMMANDS_WINDOW_LINES = 50
REASONS = ("trusted", "ordered", "task")
PATH_KINDS = ("edit", "delete", "move")


def _trusted(command: str, patterns: list[str]) -> bool:
    """Every chained segment of `command` matches a trusted pattern; no patterns, never."""
    # ponytail: substitutions are refused whole instead of parsed; `sh -c` still slips by.
    if not patterns or "$(" in command or "`" in command:
        return False
    parts = [p.strip() for p in CHAIN_SPLIT.split(command.replace("2>&1", ""))]
    if any(SHELL_TRICKS.search(part) for part in parts):
        return False
    return all(any(re.match(p, part) for p in patterns) for part in filter(None, parts)) and any(
        parts
    )


def _temp_file(path) -> str:
    """The client's own temp file for a window (an existing file under `.eurus/tmp/` on this
    host), else "": Eurus never writes to a path a participant chose."""
    if not isinstance(path, str) or not path:
        return ""
    real = os.path.realpath(os.path.expanduser(path))
    return real if "/.eurus/tmp/" in real and os.path.isfile(real) else ""


def _intent(option: dict) -> str | None:
    """The client's `intent`, else derived from the ACP `kind` (allow_once, reject_once...)."""
    kind = str(option.get("kind") or "")
    if option.get("intent"):
        return option["intent"]
    return "allow" if "allow" in kind else "deny" if "reject" in kind or "deny" in kind else None


@dataclass(kw_only=True)
class PendingPermission(Asked):
    question: str
    options: list[dict]
    tool_call: dict
    task: str = ""
    cwd: str | None = None
    auto: bool = False  # approved without a user turn since it was asked
    user_only: bool = False  # the host marked it (force push): never approved without the user
    on_choice: Callable[[dict], Awaitable[str]] | None = None
    # `session` empty (old clients): never approved without the user.

    @property
    def deny_id(self) -> str | None:
        for option in self.options:
            if option.get("intent") == "deny":
                return option["id"]
        return None


OUTBOX_TOOL = {
    "name": "acp_outbox",
    "description": (
        "The messages Eurus holds for a code agent (ACP) session that was busy; they go out "
        "together when its turn ends. list: what waits, per session. remove: the user no longer "
        "wants one sent. edit: change its text (give the complete new text). Without id, remove "
        "and edit act on the last queued message of the session. Errors: not_found, "
        "already_sent (with turnId: it went out; offer to cancel that turn), no_session."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["list", "remove", "edit"]},
            "session": {
                "type": "string",
                "description": "Session id from acp_session list. Omit for the active one "
                "(list without it covers every open session).",
            },
            "id": {"type": "string", "description": "Message id (q1, q2…) from list or queued."},
            "text": {"type": "string", "description": "New complete text, for edit."},
        },
        "required": ["action"],
        "additionalProperties": False,
    },
}


class Queued(str):
    """The `"queued"` code of `send`, which also knows the id of the message that now waits."""

    id: str

    def __new__(cls, id: str):
        obj = super().__new__(cls, "queued")
        obj.id = id
        return obj


class Notice(Entry):
    """A code agent update in the proactive queue. `text` is bounded to RESPONSE_CAP via
    offload; the rest is reachable with `recall`. `origin` is the topic it belongs to: a turn
    chain (the user's message that started it) or one subagent call."""

    def __init__(
        self,
        session: str,
        turn_id: str,
        text: str,
        kind: Literal[
            "task", "task_cancelled", "subagent_started", "subagent_completed", "outbox_dropped"
        ] = "task",
        held: bool = False,  # waits for the follow-up turn of its session (NOTICE_HOLD)
        origin: tuple | None = None,
        key: tuple | None = None,
    ) -> None:
        super().__init__(
            "acp",
            kind,
            key or (session, turn_id),
            text,
            subject=session,
            origin=origin or (session, turn_id),
        )
        self.session, self.turn_id, self.held = session, turn_id, held
        self.cover = ""  # the open tasks its result may cover, said to the model only

    def event(self, stage: str | None = None) -> dict:
        return {
            "stage": stage or self.stage,
            "session": self.session,
            "turnId": self.turn_id,
            "response": self.text,
        }


# (new kind, kind it makes obsolete or contradicts) within one origin
OBSOLETES = {("subagent_completed", "subagent_started"), ("task_cancelled", "task")}


def _label(target: dict) -> str:
    """Project folder (repo · branch when isolated) the user knows the session by."""
    cwd = str(target.get("cwd") or "").rstrip("/")
    label = os.path.basename(cwd) or str(target.get("session"))
    if target.get("repo") and target.get("branch"):  # isolated: the worktree dir is noise
        label = f"{os.path.basename(str(target['repo']).rstrip('/'))} · {target['branch']}"
    return label


def _payload(data) -> dict:
    if isinstance(data, dict):  # a core event
        return data
    try:
        value = json.loads(getattr(data, "payload", "") or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


class AcpVoice(Source):
    """Voice for the client's code agents; the queue's source "acp"."""

    def __init__(
        self,
        room,
        runtime,
        bridge: dict | None = None,
        code_agents: dict | None = None,
        builder: dict | None = None,
        core=None,
    ) -> None:
        self.room, self.runtime = room, runtime
        self.core = core if core is not None else core_client.get()
        self._listing_task: asyncio.Task | None = None
        self._relist_dirty = False
        self._rounds: set[str] = set()  # request ids with a live `_permission_rounds` task
        self.cfg = bridge or bridge_options({})
        self.agents_cfg = code_agents or code_agents_options({})
        self.builder = builder or skills_options({})["builder"]
        # Autonomous replies in a row per session since the user last spoke.
        self.auto_replies: dict[str, int] = {}
        # «Comandos · <project>» window per session: its id and lines; `windows` is set by the
        # worker when the host client declares the `content` namespace.
        self.windows = False
        # session → (windowId, file it follows): later lines rewrite that file.
        self.command_windows: dict[str, tuple[str, str]] = {}
        self.command_lines: dict[str, list[str]] = {}
        # session → turnId the open notice turn may answer; None outside such a turn.
        self._answerable: dict[str, str] | None = None
        self.host: str | None = None  # participant that declared `acp`; signals and sends go there
        self.pending: Desk = Desk()  # permissions
        self.questions = QuestionVoice(self, ROUND_TIMEOUT)
        self.queue = queue_for(runtime, room)
        self.queue.sources["acp"] = self
        self.live = LiveReply(self)  # the bridged session's answer, spoken while it writes it
        # Messages for a busy panel wait here per session and go out together when its turn
        # ends; a flow's `flow-…` message keeps its turnId (no voice tag) through the wait.
        self.outbox = AcpOutbox(
            self._emit,
            self._labelled,
            lambda: self._user_turns,
            is_active=lambda run: self.flows is None or self.flows.is_active(run),
            on_user_drop=self._outbox_dropped,
        )
        # Sessions whose turn `acp_send(interrupt)` is cancelling: its end hands the queue over.
        self._interrupting: set[str] = set()
        self._flushing: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        # Finished tasks already told: a resend of the same task is ignored (oldest go first).
        self.announced: dict[tuple[str, str], None] = {}
        self._last_send: dict[str, tuple[float, str]] = {}  # session → (monotonic, message)
        # (session, turnId) → the first turn of its chain: a queued message that starts a
        # follow-up turn belongs to the order that was in flight, so both share an origin.
        self._roots: dict[tuple[str, str], str] = {}
        self._last_root: dict[str, str] = {}  # session → root of the turn in flight
        self._open_ids: set[str] | None = None  # sessions of the last valid listing
        self._listed: list[dict] = []  # that listing, for `live_state`
        self.names: dict[str, str] = {}  # session → "project · agent", how it is first named
        self.titles: dict[str, str] = {}
        self.finished_subagents: set[str] = set()  # toolCallIds whose completion arrived
        self.labels: dict[str, str] = {}  # session → "project · agent · «title»", last listing
        self.remembered: dict[str, str] = {}  # session → id of its update in the chat history
        self.flows = None  # FlowEngine: its sessions' turn ends go to the engine (design D4)
        self.bridge_tool = function_tool(self._bridge, name="bridge")
        self.skill_build_tool = function_tool(self._skill_build, name="skill_build")
        self.outbox_tool = function_tool(self._outbox_tool, raw_schema=OUTBOX_TOOL)
        # User turns seen so far (final transcripts and routed text); the queue keeps its own.
        self._user_turns = 0
        # When the user last started to speak, and since when only newer phrases go to the agent.
        self._spoke_at = self._fresh = 0.0
        # Summary written while Eurus still speaks: (instructions, user turns, LLM task).
        self._prefetch: tuple[str, int, asyncio.Task] | None = None
        self._signals: set[asyncio.Task] = set()
        # Candidates of `rebuild()`, published while the `permission` context is active.
        self.tools = [
            function_tool(self._choose, name="permission_choose"),
            function_tool(self._describe, name="permission_describe"),
        ]

    def ref(self, entry: Entry) -> str | None:
        if isinstance(entry, Notice):
            return entry.session
        return str(entry.subject) if entry.subject else None  # a question or a permission

    @property
    def notices(self) -> dict[tuple[str, str], Notice]:
        """ACP updates waiting in the queue, in arrival order."""
        return {e.key: e for e in self.queue.entries if isinstance(e, Notice)}

    @property
    def _drain_task(self) -> asyncio.Task | None:
        return self.queue.task

    def _poke(self) -> None:
        self.queue.poke()

    # -- registration -------------------------------------------------------------------------

    def register(self, participant) -> None:
        """Listen to the core: this process is a voice client (it gets the notices)."""
        self.core.voice = True
        self.core.listeners.append(self._on_core_event)
        self.core.listeners.append(self.live.on_event)
        self.core.on_connect.append(self._on_core_connect)
        # Connected before as a plain client: say it is a voice now.
        if getattr(self.core, "connected", False):
            self._track(asyncio.create_task(self._hello()))
        self.core.keep_alive()
        self.runtime.session.on("close")(lambda _event=None: self.aclose())
        self.runtime.session.on("agent_state_changed")(self._on_state)
        self.runtime.session.on("user_input_transcribed")(self._on_transcript)
        self.runtime.session.on("user_state_changed")(self._on_user_state)

    async def _hello(self) -> None:
        try:
            await self.core.call("hello", role="voice", questions=True)
        except Exception as exc:
            logger.warning("Voice hello failed | {}", exc)
            return
        await self._on_core_connect()

    def aclose(self) -> None:
        """The session ended: this voice stops hearing the process-wide core client."""
        with contextlib.suppress(ValueError):
            self.core.listeners.remove(self._on_core_event)
        with contextlib.suppress(ValueError):
            self.core.listeners.remove(self.live.on_event)
        with contextlib.suppress(ValueError):
            self.core.on_connect.remove(self._on_core_connect)

    async def _emit(self, kind: str, payload: dict) -> None:
        state = self.runtime.state
        await self.runtime.bus.emit(kind, payload, conversation_id=state.conversation_id)

    async def on_stage(self, entry: Entry, stage: str) -> None:
        if stage == "spoken" and isinstance(entry, Notice):
            mark_told(self.runtime, entry)
        if isinstance(entry, Notice) and entry.kind == "task":
            if stage == "spoken":
                self.announced[entry.key] = None
                if len(self.announced) > ANNOUNCED_CAP:
                    del self.announced[next(iter(self.announced))]
            await self._emit(ET.CODE_AGENT_TURN_DONE, self._labelled(entry.event(), entry.session))

    async def _enter(self, cause: str, context: str = "code") -> None:
        """A signal that `context` is in play: it activates (design D9)."""
        agent = self.runtime.agent
        if agent.registry.activate({context}, cause):
            await agent.rebuild()

    async def _post(self, notice: Notice) -> None:
        """Mailbox: spoken later, batched with whatever else arrives, at a safe moment."""
        await self._enter("acp_notice")
        await self.queue.post(notice)

    # -- turn result and progress -------------------------------------------------------------

    async def acp_response(self, data) -> str:
        """Store the finished turn in the mailbox; it is spoken later at a safe moment."""
        payload = _payload(data)
        session = str(payload.get("session") or "")
        turn_id = str(payload.get("turnId") or "")
        raw = str(payload.get("response") or "")
        if payload.get("direct"):
            # Typed straight to the panel: it stays there; Eurus reads it with acp_read_last_turns.
            await self._flow_interrupt(session, "el usuario escribió directamente en su panel")
            if self._take_interrupt(session):
                await self._flush(session)
            return json.dumps({"ok": True, "direct": True})
        if session and session == self.runtime.state.bridge:
            # Spoken as is: the preview is what gets read, the rest waits in `recall`.
            cap = self.cfg["spoken_cap"]
            text = offload(raw, preview=cap, limit=cap)
        else:
            # The conclusion of a long turn is at its end: preview that, not the opening.
            text = offload(raw, limit=RESPONSE_CAP, tail=True)
        if not session or not turn_id:
            # Old clients: approximate correlation by text and arrival minute.
            session, turn_id = "unknown", f"{hash(text[:200])}-{int(time.time() // 60)}"
        if (session, turn_id) in self.notices or (session, turn_id) in self.announced:
            return json.dumps({"ok": True, "duplicate": True})
        interrupted = self._take_interrupt(session)  # whatever way the turn ended
        cut = self.live.ended(session) or interrupted
        if payload.get("stopReason") == "cancelled":
            # Stopped on request: kept in the activity for "what did it get done?", never
            # announced, and the outbox waits for the next finished turn or "continúa"
            # (unless it was cut to hand it a correction).
            notice = Notice(session, turn_id, text)
            await self._emit(ET.CODE_AGENT_TURN_DONE, {**notice.event(), "stopReason": "cancelled"})
            await self._flow_interrupt(session, "el usuario canceló su turno")
            self._release(session)  # the follow-up was stopped: what waited for it goes now
            origin = (session, self._roots.get((session, turn_id), turn_id))
            if any(e.origin == origin and e.kind == "task" for e in self.queue.entries):
                # Something about this chain still waits or sounds: it is no longer true.
                await self._post(Notice(session, turn_id, "", "task_cancelled", origin=origin))
            if cut:  # stopped to correct it, not just to stop: the agent gets the queue now
                await self._flush(session)
            self._poke()
            return json.dumps({"ok": True, "cancelled": True})
        if self.flows is not None and self.flows.takes(session, turn_id):
            # A flow stage turn: kept in the activity, judged by the engine, never announced;
            # the engine's continuation carries the outbox (design D4).
            notice = Notice(session, turn_id, text)
            await self._emit(ET.CODE_AGENT_TURN_DONE, self._labelled(notice.event(), session))
            self._track(asyncio.create_task(self.flows.on_turn(session, turn_id, raw)))
            return json.dumps({"ok": True, "flow": True})
        if payload.get("asked") or payload.get("question") in self.questions.open:
            # The question itself is asked; answered before this arrived, there is nothing to say.
            return json.dumps({"ok": True, "question": True})
        if self.flows is not None:
            self.flows.heard(session, raw)  # a paused stage's panel: resume reads this answer
        if session == self.runtime.state.bridge:
            # Bridged: only the newest reply is worth reading; older ones are in the panel.
            for notice in list(self.notices.values()):
                if (
                    notice.kind == "task"
                    and notice.session == session
                    and notice.stage == "received"
                    and notice not in self.queue.playing
                ):
                    await self._discard(notice)
        self._release(session)  # this is the turn they waited for
        # Queued messages start a follow-up turn now; it often restates this one's results.
        follow_up = session != self.runtime.state.bridge and bool(self.outbox.pending(session))
        root = self._roots.get((session, turn_id), turn_id)
        notice = Notice(session, turn_id, text, held=follow_up, origin=(session, root))
        told = self.live.told == (session, turn_id)  # already heard while it was written
        if told and payload.get("stopReason") == "error":  # all but how it ended
            notice.text, told = "Error: " + raw.rpartition("\n\nError: ")[2], False
        ended = payload.get("stopReason") in (None, "end_turn")
        if told:
            notice.stage = "spoken"
            await self.on_stage(notice, "spoken")
        elif ended and (
            turn_id.startswith(SEEN_TURN)
            or (turn_id.startswith(ACK_TURN) and session != self.runtime.state.bridge)
        ):
            # Seen on screen, or an answer Eurus carries out itself: kept, not announced.
            self.announced[notice.key] = None
            await self._emit(ET.CODE_AGENT_TURN_DONE, self._labelled(notice.event(), session))
        else:
            tasks = self.questions.tasks
            if ended and tasks is not None:
                try:
                    notice.cover = await tasks.cover(session)
                except Exception as exc:  # the notice goes out without them
                    logger.warning("Open tasks not read | {}", exc)
            await self._post(notice)
        await self._flush(session)  # the panel is idle now: hand it what waited
        if self.flows is not None and not self.outbox.pending(session):
            self.flows.delivered(session)  # a queued flow message went out with it
        if follow_up and self.outbox.pending(session):
            self._release(session)  # not delivered: no follow-up turn to wait for
            self._poke()
        elif follow_up:
            asyncio.get_running_loop().call_later(NOTICE_HOLD + 0.1, self._poke)
        return json.dumps({"ok": True})

    async def _flow_interrupt(self, session: str, reason: str) -> None:
        if self.flows is not None and session:
            await self.flows.interrupt(session, reason)

    async def _discard(self, notice: Notice) -> None:
        await self.queue.drop(notice)

    async def clear(self) -> None:
        """resetContext: the conversation starts over, the whole queue goes with it."""
        await self.queue.clear()
        await self._forget_all()

    async def release(self) -> None:
        """Leaving `code`: only ACP's entries and state go; other sources keep waiting."""
        await self.queue.clear(source="acp")
        await self._forget_all()

    async def _forget_all(self) -> None:
        self._interrupting.clear()
        await self.outbox.clear()  # a flow's queued message survives, like its run
        self.auto_replies.clear()
        self.remembered.clear()  # the history they lived in is gone
        for pending in list(self.pending.values()):  # open questions die with the context
            if not pending.future.done():
                pending.future.set_result(None)
        await self.bridge_exit(quiet=True)

    # -- client RPC and outbox ----------------------------------------------------------------

    async def _rpc(self, method: str, payload: dict) -> dict:
        """Code-agent operations go to the core; the rest (windows) to the host client."""
        if method in ops.METHODS:
            return await self._acp(method, payload)
        return await self._client_rpc(method, payload)

    async def _acp(self, method: str, payload: dict) -> dict:
        return await ops.call(self.core, method, payload)

    # -- core events ----------------------------------------------------------------------------

    async def _on_core_event(self, msg: dict) -> None:
        ev = msg.get("ev")
        if ev == "notice":
            notice = msg.get("notice") or {}
            await self.acp_response(notice)
            try:
                await self.core.call("ack", notice=notice.get("key"))
            except Exception as exc:
                logger.warning("Notice ack failed | {}", exc)
        elif ev == "request":
            await self._request_from_core(msg.get("request") or {})
        elif ev == "card":
            self.questions.changed(msg)
        elif ev == "resolved":
            await self.questions.resolved(str(msg.get("request") or ""), msg)
            await self.cancel_permission({**msg, "requestId": msg.get("request")})
        elif ev == "tool_call":
            await self.acp_tool_call(msg)
        elif ev in ("sessions", "closed"):
            self._relist()

    async def _on_core_connect(self) -> None:
        """(Re)connected: permissions that waited for a voice, and the sessions as they are."""
        try:
            pending = (await self.core.call("requests")).get("requests") or []
        except Exception as exc:
            logger.warning("Core requests not read | {}", exc)
            pending = []
        else:
            # Requests the core no longer holds (it restarted) would block the queue forever.
            alive = {str(r.get("id") or "") for r in pending}
            of_agents = [r for r, p in self.pending.items() if p.on_choice is None]
            for rid in [r for r in of_agents if r not in alive]:
                await self.cancel_permission({"requestId": rid})
            for rid in [r for r in self.questions.open if r not in alive]:
                await self.questions.resolved(rid)
        for request in pending:
            await self._request_from_core(request)
        if self.live.session is not None:  # a new connection views nothing yet
            await self.live.follow(self.live.session)
        self._relist()

    def _relist(self) -> None:
        """One listing for a burst of `sessions` events (busy, plan, waiting change often)."""
        self._relist_dirty = True  # an event during a listing makes it run once more
        if self._listing_task is None or self._listing_task.done():

            async def later() -> None:
                while self._relist_dirty:
                    self._relist_dirty = False
                    await asyncio.sleep(0.3)
                    await self._listing()

            self._listing_task = asyncio.create_task(later())

    async def _request_from_core(self, request: dict) -> None:
        if request.get("kind") == "question":
            await self.questions.add(request)
        else:
            self._permission_from_core(request)

    def _permission_from_core(self, request: dict) -> None:
        """A permission the core holds: Eurus asks by voice and answers with `respond`. File
        writes stay with the screens (a diff is not something to read aloud)."""
        rid = str(request.get("id") or "")
        if request.get("kind") != "permission" or not rid or rid in self._rounds:
            return
        self._rounds.add(rid)
        tool_call = request.get("toolCall") if isinstance(request.get("toolCall"), dict) else {}
        payload = {
            "requestId": rid,
            "session": request.get("session") or "",
            "task": request.get("task") or "",
            "question": tool_call.get("title") or "",
            "options": request.get("options") or [],
            "toolCall": tool_call,
            "userOnly": request.get("userOnly") is True,
        }
        self._track(asyncio.create_task(self._permission_rounds(payload)))

    async def _permission_rounds(self, payload: dict) -> None:
        try:
            while True:
                result = json.loads(await self.request_permission(payload))
                if result.get("decision") != "timeout":
                    break
        except Exception:
            logger.exception("Permission not asked by voice | {}", payload["requestId"])
            return  # the screens still show it
        finally:
            self._rounds.discard(payload["requestId"])
        if result.get("decision") == "answered":
            try:
                await self.core.call(
                    "respond", request=payload["requestId"], option=result["optionId"]
                )
            except Exception as exc:
                logger.warning("Permission answer not delivered | {}", exc)

    async def _client_rpc(self, method: str, payload: dict, timeout: float = CALL_TIMEOUT) -> dict:
        raw = await self.room.local_participant.perform_rpc(
            destination_identity=self._client_identity(),
            method=method,
            payload=json.dumps(payload, ensure_ascii=False),
            response_timeout=timeout,
        )
        result = json.loads(raw or "{}")
        return result if isinstance(result, dict) else {}

    async def ask_card(self, request_id: str, question: str, options: list[dict]) -> str | None:
        """A card in the client's confirmation window; None if nobody chose."""
        title, _, detail = question.partition("\n")
        kinds = {"accept": "allow_once", "reject": "reject_once"}
        payload = {
            "requestId": request_id,
            "question": title,
            # With a card the client asks inside its chat while that is in view.
            "card": {"title": title, "detail": detail},
            "options": [
                {"optionId": o["id"], "name": o["label"], "kind": kinds.get(o["id"], "")}
                for o in options
            ],
        }
        answer = await self._client_rpc("requestPermissionFromBrain", payload, CARD_TIMEOUT)
        return answer.get("optionId")

    async def _sessions(self) -> list[dict]:
        """Open panels, or [] when the client could not say."""
        return await self._listing() or []

    async def _listing(self) -> list[dict] | None:
        """Open panels, None if unknown. A valid list also forgets what closed panels left:
        their notices, their outbox and the bridge to them."""
        try:
            result = await self._rpc("listAcpSessions", {})
        except Exception as exc:
            logger.warning("listAcpSessions failed | {}", exc)
            return None
        if not isinstance(result.get("sessions"), list):
            return None  # failure is not "no sessions": keep everything
        sessions = [s for s in result["sessions"] if isinstance(s, dict)]
        open_ids = {s.get("session") for s in sessions}
        self._open_ids, self._listed = {str(i) for i in open_ids}, sessions
        registry = getattr(self.runtime.agent, "registry", None)
        if registry is not None and registry.set_state("core", "acp_sessions", len(sessions)):
            await self.runtime.agent.rebuild()  # `code` follows the core's open sessions
        for s in sessions:
            agent, title = s.get("profileName"), s.get("title")
            self.names[str(s.get("session"))] = _label(s) + (f" · {agent}" if agent else "")
            self.titles[str(s.get("session"))] = str(title or "")
            self.labels[str(s.get("session"))] = (
                _label(s) + (f" · {agent}" if agent else "") + (f" · «{title}»" if title else "")
            )
        bridge = self.runtime.state.bridge
        if bridge is not None and bridge not in open_ids:
            await self.bridge_exit()
        for notice in list(self.notices.values()):
            # Subagent events and old clients without `session` are kept.
            if notice.kind == "task" and notice.session != "unknown":
                if notice.session not in open_ids and notice not in self.queue.playing:
                    await self._discard(notice)
        await self.outbox.set_open(open_ids)  # what waited for a closed panel is dropped
        if self.flows is not None:
            await self.flows.closed(open_ids)
        closed = {s for s in self.remembered if s not in open_ids and s != "unknown"}
        if closed:
            await self._rewrite_history([], closed)
        return sessions

    def live_state(self) -> str:
        """The open sessions with their state and task, and what waits for the user's answer, as
        the core last told them. "" when there is nothing open."""
        lines = []
        for s in self._listed:
            sid = str(s.get("session"))
            state = s.get("state") or ("working" if s.get("busy") else "idle")
            notes = [state, *(["active"] if s.get("isActive") else [])]
            notes += [f"task {s['task']}"] if s.get("task") else []
            notes += ["panel closed"] if s.get("hidden") else []
            lines.append(f"- {self.labels.get(sid) or sid}: {', '.join(notes)}")
        out = ["Open code-agent sessions:", *lines] if lines else []
        waiting = [
            f"- {self.labels.get(p.session) or 'a session'}: "
            f"{(p.request.get('card') or {}).get('title') or 'a question'}"
            for p in self.questions.open.waiting()
        ] + [
            f"- {self.labels.get(p.session) or 'a session'} asks permission: {p.question}"
            for p in self.pending.waiting()
        ]
        return "\n".join([*out, *(["Waiting for the user's answer:", *waiting] if waiting else [])])

    async def _resolve(self, session: str | None) -> dict | None:
        """The named panel, else the active one, else the only one."""
        sessions = await self._sessions()
        if session is not None:
            return next((s for s in sessions if s.get("session") == session), None)
        active = next((s for s in sessions if s.get("isActive")), None)
        return active or (sessions[0] if len(sessions) == 1 else None)

    def _labelled(self, payload: dict, session: str) -> dict:
        """`label` (project · agent · «title») when known, for the conversation context lines."""
        label = self.labels.get(session)
        return {**payload, "label": label} if label else payload

    async def _outbox_dropped(self, entry: Entry) -> None:
        """A message the user asked for never reached its session: Eurus says so."""
        session = str(entry.subject)
        await self._post(
            Notice(session, f"outbox:{entry.key[1]}", entry.text, kind="outbox_dropped")
        )

    def _rooted(self, session: str, turn_id: str | None, entries: list[Entry]) -> None:
        """A turn started: its chain root is the one of the messages it carries, else itself."""
        if not turn_id:
            return
        root = next((e.data.get("root") for e in entries if e.data.get("root")), None) or turn_id
        self._roots[(session, turn_id)] = self._last_root[session] = root
        while len(self._roots) > 256:
            del self._roots[next(iter(self._roots))]

    async def _deliverable(self, session: str | None, text: str | None = None):
        """What goes out to a free session: what waited (still valid), then `text` if given.
        (message, entries, turnId); the message is None when there is nothing."""
        entries = await self.outbox.due(session or "") if session else []
        texts = [e.text for e in entries] + ([text] if text is not None else [])
        return (compose(texts) if texts else None), entries, self.outbox.turn_id(entries)

    async def send(
        self,
        session: str,
        text: str,
        attachments: bool = False,
        turn_id: str | None = None,
        run: str | None = None,
    ) -> str:
        """Event-mode send. "sent", "queued" (panel busy, kept in the outbox; carries `.id`) or
        "error". `attachments`: the client adds the files of the user's last typed message.
        `turn_id`: the client uses it as is; a `flow-` one is not a voice turn (no voice tag).
        `run`: the flow it belongs to, the origin of its queued message."""
        message, waiting, queued_turn = await self._deliverable(session, text)
        payload = {"message": message, "session": session, "waitForResponse": False}
        if attachments:
            payload["attachments"] = True
        turn_id = turn_id or queued_turn
        if turn_id:
            payload["turnId"] = turn_id
        try:
            result = await self._rpc("sendToAcp", payload)
        except Exception as exc:
            logger.warning("sendToAcp failed | {}", exc)
            return "error"
        if result.get("success"):
            self._rooted(session, result.get("turnId") or turn_id, waiting)
            await self.outbox.delivered(waiting, message, result.get("turnId") or turn_id)
            return "sent"
        if result.get("error") == "waiting_answer":
            return "waiting"  # paused on its question: never queued behind it
        if result.get("error") == "busy":
            return Queued(
                await self.outbox.add(session, text, turn_id, run, self._last_root.get(session))
            )
        logger.warning("sendToAcp rejected | {}", result.get("error"))
        return "error"

    async def _flush(self, session: str) -> None:
        """Deliver the session's outbox as one message; a busy panel keeps it for the next end."""
        async with self._flushing[session]:
            await self._flush_now(session)

    async def _flush_now(self, session: str) -> None:
        message, entries, turn_id = await self._deliverable(session)
        if message is None:
            return
        payload = {"message": message, "session": session, "waitForResponse": False}
        if turn_id:
            payload["turnId"] = turn_id
        try:
            result = await self._rpc("sendToAcp", payload)
        except Exception as exc:
            logger.warning("Outbox delivery failed | {}", exc)
            return
        if result.get("success"):
            self._rooted(session, result.get("turnId") or turn_id, entries)
            await self.outbox.delivered(entries, message, result.get("turnId") or turn_id)

    def wrap_tools(self, tools: list) -> list:
        """`acp_send` learns the outbox: a busy session queues instead of failing, an idle
        one gets what waited. `acp_session` cancel finds its session and skips idle ones; its
        list says what waits per session."""
        wrappers = {
            "acp_send": self._wrap_send,
            "acp_session": self._wrap_session,
            "acp_cancel": self._wrap_cancel,  # an older client's own tools
            "acp_list_sessions": self._wrap_list,
        }
        wrapped = []
        for t in tools:
            name = get_raw_function_info(t).name if is_raw_function_tool(t) else ""
            wrapped.append(wrappers[name](t) if name in wrappers else t)
        return wrapped

    def own_card(self, said: str) -> None:
        """A form Eurus wrote in its reply, like a session does: the host holds it."""
        if card := questions.own_form(said):
            task = asyncio.create_task(self._open_card(card))
            self._signals.add(task)
            task.add_done_callback(self._signals.discard)

    async def _open_card(self, card: dict) -> None:
        try:
            question = (await self.core.call("question", card=card))["question"]
            host = [p["id"] for p in question["card"]["parts"]]
            self.questions.exercises[question["id"]] = (card, host)
            parts = json.dumps(cards.described(question, {})["parts"], ensure_ascii=False)
            agent = self.runtime.agent
            ctx = agent.chat_ctx.copy()
            ctx.add_message(
                role="user",
                content=f"Tu tarjeta «{card.get('title')}» está en pantalla (question_id "
                f"{question['id']}). Lo que responda por voz entra con question_answer (ops y "
                f"luego la opción `send`). Partes: {parts}",
                extra={ATTACHED: True},
            )
            await agent.update_chat_ctx(ctx)
        except Exception as exc:
            logger.warning("Card not opened | {}", exc)

    async def _outbox_tool(self, raw_arguments: dict) -> str:
        """`acp_outbox`: see what waits for a busy session, drop it or change it."""
        action, id = raw_arguments.get("action"), raw_arguments.get("id")
        if action == "list":
            sessions = await self._sessions()
            if raw_arguments.get("session"):
                sessions = [s for s in sessions if s.get("session") == raw_arguments["session"]]
            if not sessions:
                return json.dumps({"success": False, "error": "no_session"})
            now = time.monotonic()
            listing = [
                {
                    "session": str(s["session"]),
                    "label": self.labels.get(str(s["session"])) or _label(s),
                    "queued": [
                        {
                            "id": e.key[1],
                            "text": offload(e.text, limit=300),
                            "age": round(now - e.received_at),
                            "flow": bool(e.data["run"]),
                        }
                        for e in self.outbox.pending(str(s["session"]))
                    ],
                }
                for s in sessions
            ]
            return json.dumps({"success": True, "sessions": listing}, ensure_ascii=False)
        target = await self._resolve(raw_arguments.get("session") or self.runtime.state.bridge)
        if target is None:
            return json.dumps({"success": False, "error": "no_session"})
        session = str(target["session"])
        self.queue.touch(session)
        if action not in ("remove", "edit"):
            return json.dumps({"success": False, "error": "unknown_action"})
        text = str(raw_arguments.get("text") or "").strip()
        if action == "edit" and not text:
            return json.dumps({"success": False, "error": "text_required"})
        pending = self.outbox.pending(session)
        entry = self.outbox.get(session, str(id)) if id else (pending[-1] if pending else None)
        if entry is None:
            if id and (session, str(id)) in self.outbox.sent:
                turn = self.outbox.sent[(session, str(id))]
                return json.dumps({"success": False, "error": "already_sent", "turnId": turn})
            return json.dumps({"success": False, "error": "not_found"})
        if action == "remove":
            await self.outbox.remove(entry, "user")
        else:
            await self.outbox.replace(entry, text)
        return json.dumps({"success": True, "session": session, "id": entry.key[1]})

    def _take_interrupt(self, session: str) -> bool:
        """Whether `acp_send(interrupt)` was cutting this turn; the mark is gone after this."""
        marked = session in self._interrupting
        self._interrupting.discard(session)
        return marked

    async def _interrupt(self, session: str, queued: dict, busy: bool = True) -> str:
        """`acp_send(interrupt)`: `queued` waits; cancel the turn so its end delivers the queue."""
        id = queued["id"]

        def gone() -> str | None:
            if self.outbox.get(session, id) is not None:
                return None
            if (session, id) not in self.outbox.sent:
                return json.dumps({"success": False, "error": "not_found"})
            turn = self.outbox.sent[(session, id)]
            return json.dumps({"success": True, "session": session, "turnId": turn})

        if not busy:  # nothing to cancel: what a stop left waiting goes out now
            await self._flush(session)
            return gone() or json.dumps(queued)
        async with self._flushing[session]:
            pass  # the turn just ended: cancelling now would cut the one that carries the message
        if reply := gone():
            return reply
        self._interrupting.add(session)
        if await self.cancel_turn(session):
            return json.dumps({**queued, "interrupting": True})
        self._interrupting.discard(session)
        return gone() or json.dumps({**queued, "success": False, "error": "cancel_failed"})

    async def _replace(
        self, session: str | None, id: str, text: str, interrupt: bool = False
    ) -> str:
        """`acp_send(replaces=id)`: the correction takes the place of a message still waiting."""
        target = await self._resolve(session or self.runtime.state.bridge)
        if target is None:
            return json.dumps({"success": False, "error": "no_session"})
        session = str(target["session"])
        async with self._flushing[session]:  # a delivery under way takes the old text with it
            entry = self.outbox.get(session, id)
            if entry is not None:
                await self.outbox.replace(entry, text)
        if entry is not None:
            queued = {
                "success": True,
                "queued": True,
                "session": session,
                "id": id,
                "replaced": True,
            }
            if interrupt:
                return await self._interrupt(session, queued, busy=bool(target.get("busy")))
            return json.dumps(queued)
        if (session, id) in self.outbox.sent:
            turn = self.outbox.sent[(session, id)]
            return json.dumps({"success": False, "error": "already_sent", "turnId": turn})
        return json.dumps({"success": False, "error": "not_found"})

    def _wrap_list(self, tool):
        """`queued` per session: how many messages wait for its turn to end. Every session, with
        the total and without empty fields."""

        async def invoke(raw_arguments: dict) -> str:
            raw = await tool(raw_arguments=raw_arguments)
            try:
                result = json.loads(raw)
                for panel in result["sessions"]:
                    panel["queued"] = len(self.outbox.pending(str(panel.get("session"))))
                result["total"] = len(result["sessions"])
            except (ValueError, KeyError, TypeError, AttributeError):
                return raw
            if result.get("success") is not False:
                result = without_empty(result)
            return json.dumps(result, ensure_ascii=False)

        return function_tool(invoke, raw_schema=get_raw_function_info(tool).raw_schema)

    def _wrap_session(self, tool):
        """`acp_session`: cancel and list get what `acp_cancel` and `acp_list_sessions` had."""
        cancel, listing = self._wrap_cancel(tool), self._wrap_list(tool)

        async def invoke(raw_arguments: dict) -> str:
            action = raw_arguments.get("action")
            inner = cancel if action == "cancel" else listing if action == "list" else tool
            return await inner(raw_arguments=raw_arguments)

        return function_tool(invoke, raw_schema=get_raw_function_info(tool).raw_schema)

    def _wrap_cancel(self, tool):
        """Stopping keeps the queue: the answer says how many messages still wait (`queued`)."""

        async def invoke(raw_arguments: dict) -> str:
            target = await self._resolve(raw_arguments.get("session") or self.runtime.state.bridge)
            if target is None:
                return json.dumps({"success": False, "error": "no_session"})
            session = str(target["session"])
            self._interrupting.discard(session)  # "stop" wins over a correction on its way
            if not target.get("busy"):
                return json.dumps({"success": False, "error": "idle"})  # nothing to stop
            raw = await tool(raw_arguments={**raw_arguments, "session": session})
            try:
                result = json.loads(raw)
            except ValueError:
                return raw
            if not isinstance(result, dict) or not result.get("success"):
                return raw
            queued = len(self.outbox.pending(session))
            return json.dumps({**result, "queued": queued}, ensure_ascii=False)

        return function_tool(invoke, raw_schema=get_raw_function_info(tool).raw_schema)

    def _note_send(self, raw: str, text: str) -> None:
        """Log a send that follows the previous one to the same session too closely."""
        try:
            session = json.loads(raw).get("session")
        except (ValueError, AttributeError):
            return
        if not session:
            return  # failed send: nothing reached the agent
        now = time.monotonic()
        previous = self._last_send.get(session)
        self._last_send[session] = (now, text)
        if previous and now - previous[0] < REPEAT_WINDOW:
            logger.warning(
                "Repeated send? | session={} gap={:.1f}s | previous={!r} | new={!r}",
                session,
                now - previous[0],
                previous[1],
                text,
            )

    def _wrap_send(self, tool):
        async def invoke(raw_arguments: dict) -> str:
            raw = await dispatch(raw_arguments)
            self._note_send(raw, str(raw_arguments.get("message") or ""))
            try:
                session = json.loads(raw).get("session")
            except (ValueError, AttributeError):
                session = None
            if session:
                self.queue.touch(str(session))  # the user just addressed it: it is in focus
            return raw

        async def dispatch(raw_arguments: dict) -> str:
            answerable = self._answerable
            purpose = raw_arguments.get("purpose")
            named = raw_arguments.get("user_named") and answerable is None
            raw_arguments = {
                k: v for k, v in raw_arguments.items() if k not in ("purpose", "user_named")
            }
            if raw_arguments.get("interrupt") and (
                answerable is not None or raw_arguments.get("waitForResponse")
            ):  # only the user cuts a turn, and the answer comes later
                return json.dumps({"success": False, "error": "interrupt_not_allowed"})
            if purpose == "code" and not named:
                target = await self._resolve(raw_arguments.get("session"))
                own = target and target.get("kind") == "code" and target.get("task")
                if target and target.get("used") and not own:  # not for new code
                    return json.dumps({"success": False, "error": "needs_new_session"})
            if answerable is None:
                return await send(raw_arguments)
            # Inside a notice turn every send is an autonomous reply: only to a session that
            # just finished, and only below the limit.
            session = raw_arguments.get("session")
            if not session:
                target = await self._resolve(None)
                session = str(target.get("session")) if target else None
            if session not in answerable:
                return json.dumps({"success": False, "error": "auto_reply_not_allowed"})
            if self.auto_replies.get(session, 0) >= self.agents_cfg["auto_reply_limit"]:
                return json.dumps({"success": False, "error": "auto_reply_limit"})
            raw = await send({**raw_arguments, "session": session})
            try:
                ok = json.loads(raw).get("success") is True
            except (ValueError, AttributeError):
                ok = False
            if ok:
                self.auto_replies[session] = self.auto_replies.get(session, 0) + 1
                text = str(raw_arguments.get("message") or "")
                await self._emit(
                    ET.CODE_AGENT_AUTO_REPLY,
                    {"session": session, "turnId": answerable[session], "text": text},
                )
            return raw

        async def send(raw_arguments: dict) -> str:
            session, waiting = raw_arguments.get("session"), []
            text = str(raw_arguments.get("message") or "")
            inline = raw_arguments.get("waitForResponse")
            interrupt = bool(raw_arguments.get("interrupt"))
            args = {k: v for k, v in raw_arguments.items() if k not in ("replaces", "interrupt")}
            if raw_arguments.get("replaces") and not inline:
                return await self._replace(session, str(raw_arguments["replaces"]), text, interrupt)
            if self.outbox and not inline:
                if not session:
                    target = await self._resolve(None)
                    session = str(target.get("session")) if target else None
                message, waiting, turn = await self._deliverable(session, text)
                if waiting:
                    args = {**args, "message": message, "session": session}
                    if turn:
                        args["turnId"] = turn
            raw = await tool(raw_arguments=args)
            try:
                result = json.loads(raw)
            except ValueError:
                return raw
            if isinstance(result, dict) and result.get("success") and session:
                self._rooted(session, result.get("turnId"), waiting)
                await self.outbox.delivered(waiting, args["message"], result.get("turnId"))
            paused = isinstance(result, dict) and result.get("error") == "waiting_answer"
            if paused and not inline and self._answerable is None:
                # The user's words to a session paused on its question are the answer, as in
                # bridge: they never wait behind it, nor come back refused.
                sid = session or str((await self._resolve(None) or {}).get("session") or "")
                asked = next((q for q in self.questions.open.waiting() if q.session == sid), None)
                if asked is not None:
                    done = await self.core.call(
                        "respond", request=asked.request_id, by="user", text=text
                    )
                    if isinstance(done, dict) and done.get("ok"):
                        extra = {k: done[k] for k in ("turnId", "queued") if k in done}
                        answered = {"success": True, "session": sid, "answered": True}
                        return json.dumps({**answered, **extra})
            busy = isinstance(result, dict) and result.get("error") == "busy"
            if not busy or inline:
                return raw
            if not session:
                target = await self._resolve(None)
                if target is None:
                    return raw
                session = str(target.get("session"))
            id = await self.outbox.add(session, text, root=self._last_root.get(session))
            queued = {"success": True, "queued": True, "session": session, "id": id}
            return await self._interrupt(session, queued) if interrupt else json.dumps(queued)

        return function_tool(invoke, raw_schema=get_raw_function_info(tool).raw_schema)

    # -- bridge: the user talks to one session directly ----------------------------------------

    async def bridge_enter(self, session: str | None = None, fresh: bool = False) -> str:
        """`fresh`: turned on by hand; a phrase already under way when it happened is not for the
        agent (a video, a conversation in the room)."""
        target = await self._resolve(session)
        if target is None:
            return "no_session"
        sid = str(target.get("session"))
        state = self.runtime.state
        if fresh:
            self._fresh = time.monotonic()
        if state.bridge == sid:
            return "unchanged"
        self.queue.touch(sid)
        state.bridge, state.bridge_label = sid, _label(target)
        state.bridge_cwd = str(target.get("repo") or target.get("cwd") or "").rstrip("/")
        await self._enter("setBridge")
        await self._flow_interrupt(sid, "el usuario entró en puente con la sesión")
        await self._emit(ET.BRIDGE_CHANGED, {"active": True, "session": sid})
        await self._publish_bridge(sid)
        self._track(asyncio.create_task(self.live.follow(sid)))
        self._say(self.cfg["phrases"]["enter"])
        return "bridge_on"

    async def _publish_bridge(self, session: str | None) -> None:
        """Participant attributes `eurus.bridge` (session) and `eurus.bridge.label` (its project):
        the desktop app puts that session first in its multi-agent window and its call label says
        who hears the user. Cosmetic, so a failure never blocks the bridge."""
        label = self.runtime.state.bridge_label if session else ""
        try:
            attrs = {"eurus.bridge": session or "", "eurus.bridge.label": label}
            await self.room.local_participant.set_attributes(attrs)
        except Exception as exc:
            logger.debug("eurus.bridge attribute failed | {}", exc)

    async def bridge_exit(self, *, quiet: bool = False) -> str:
        state = self.runtime.state
        if state.bridge is None:
            return "unchanged"
        state.bridge, state.bridge_label, state.bridge_cwd = None, "", ""
        await self._emit(ET.BRIDGE_CHANGED, {"active": False, "session": None})
        await self._publish_bridge(None)
        self._track(asyncio.create_task(self.live.follow(None)))
        if not quiet:
            self._say(self.cfg["phrases"]["exit"])
        return "bridge_off"

    def _say(self, text: str) -> None:
        try:
            self.runtime.session.say(text)
        except Exception as exc:
            logger.warning("Fixed phrase not spoken | {}", exc)

    async def route_turn(self, text: str, attachments: bool = False) -> str | None:
        """One user turn under the bridge: the text Eurus must answer, or None if the agent got it.

        A pending permission always goes to the model. So does a turn with the assistant's
        name among its first words (returned without it). Everything else goes to the bridged
        session; a busy panel queues it, silently, and the brain's model tells whether those
        words cut the turn in progress.
        """
        self._user_turn()
        own = self._for_eurus(text)
        if own is not None:
            return own
        if self._spoke_at < self._fresh:
            logger.info("Puente | frase empezada antes de activarlo: descartada")
            return None
        bridge = self.runtime.state.bridge
        # Only the agent's panel keeps it: not Eurus' conversation, history or model.
        code = await self.send(bridge, text, attachments=attachments)
        if code == "waiting":  # the user is talking to the paused session: that is the answer
            asked = next((p for p in self.questions.open.waiting() if p.session == bridge), None)
            if asked is not None:
                await self.core.call("respond", request=asked.request_id, by="user", text=text)
        if code == "error":
            return text  # let the model see and report the failure (it is logged as its turn)
        if code == "queued":
            self.live.heard(text)
        return None

    async def cancel_turn(self, session: str) -> bool:
        """True if the client took the cancellation; the turn's end arrives later."""
        try:
            result = await self._rpc("cancelAcp", {"session": session})
        except Exception as exc:
            logger.warning("cancelAcp failed | {}", exc)
            return False
        if not result.get("success"):
            logger.warning("cancelAcp rejected | {}", result.get("error"))
        return bool(result.get("success"))

    def _for_eurus(self, text: str) -> str | None:
        """The one routing rule: the text Eurus answers (its name stripped), or None when the
        bridged session takes the turn. A pending permission always stays with Eurus, and so does
        a card with fields of that session: what is said fills it in, it does not close it."""
        bridge = self.runtime.state.bridge
        if bridge is None or self.pending or self.questions.holds_form(bridge):
            return text
        cfg = self.cfg
        return addressed_to_assistant(text, cfg["name"], cfg["aliases"], cfg["fuzzy_threshold"])

    def takes(self, text: str) -> bool:
        """The bridged session gets this turn, so no model call may start for it."""
        return self._for_eurus(text) is None

    async def _bridge(self, action: Literal["enter", "exit"], session: str | None = None) -> str:
        """Talk directly to a code agent session, or stop doing so.

        With "enter", everything the user says goes to that session without you in between,
        and the agent's replies are read aloud as they come. The user reaches you again by
        starting a turn with your name; "exit" returns to the normal mode. Use "enter" when
        the user wants a sustained back-and-forth with the agent; use "exit" when they ask to
        come back or the session is done.

        Args:
            action: "enter" or "exit".
            session: Session id to bridge; omitted means the active panel.
        """
        code = await (self.bridge_enter(session) if action == "enter" else self.bridge_exit())
        if code in ("bridge_on", "bridge_off"):
            raise StopResponse()  # the fixed phrase already confirmed it
        if code == "no_session":
            return "No code agent session is open; offer to create one."
        return "Already in that mode."

    def _spoken(self, batch: list[Notice]) -> str:
        phrases = self.cfg["phrases"]
        parts = []
        for notice in batch:
            clean = STALE_TEXT if notice.stage == "stale" else strip_for_speech(notice.text)
            more = f" {phrases['more']}" if "[ref r" in notice.text else ""
            parts.append((clean or phrases["empty"]) + more)
        return " ".join(parts)

    # -- delivery: the queue's Source hooks ---------------------------------------------------

    # The queue asks these of its source "acp" (docs/code-agents.md, «Avisos»).

    def merge(self, old: Entry, new: Entry) -> Merge:
        """A subagent's end makes its start obsolete; a cancelled turn, its announcement; two
        turns of one chain accumulate (the base rule)."""
        if (new.kind, old.kind) in OBSOLETES:
            return Merge(new, obsolete=True)
        return super().merge(old, new)

    def contradicts(self, playing: Entry, new: Entry) -> bool:
        return (new.kind, playing.kind) in OBSOLETES

    async def check(self, entry: Entry):
        """Right before speaking: its session still open; a subagent start only if it has not
        finished already."""
        if not isinstance(entry, Notice):
            return Keep()
        if entry.kind == "subagent_started" and entry.origin[1] in self.finished_subagents:
            return Drop()
        gone = self._open_ids is not None and entry.session not in self._open_ids
        if entry.kind == "task" and entry.session != "unknown" and gone:
            return Drop()
        return Keep()

    def cuttable(self) -> bool:
        return self._answerable is None  # an autonomous reply may be calling `acp_send`

    def topic(self, entry: Entry) -> str | None:
        """What the user asked of that session (their last message), else its title."""
        session = str(entry.subject)
        last = self._last_send.get(session)
        text = last[1] if last else self.titles.get(session, "")
        text = " ".join(text.split())
        return (text[:60].rstrip() + "…" if len(text) > 60 else text) or None

    def name(self, entry: Entry) -> str | None:
        return self.names.get(str(entry.subject)) or None

    def body(self, entry: Entry) -> str:
        if not isinstance(entry, Notice):
            return entry.text
        body = STALE_TEXT if entry.stage == "stale" else entry.text or "(empty)"
        return {
            "subagent_started": f"subagent '{entry.text}' started",
            "subagent_completed": f"subagent finished, report: {body}",
            "outbox_dropped": f"the message you queued for it was not sent: {body}",
            "task_cancelled": "the turn was cancelled",
            "task": f"{body}\n{entry.cover}" if entry.cover and entry.stage != "stale" else body,
        }.get(entry.kind, body)

    def bridged(self) -> set:
        bridge = self.runtime.state.bridge
        return {bridge} if bridge else set()

    def open_subjects(self) -> set:
        return set(self._open_ids or ())

    def ready(self, entry: Entry) -> bool:
        held = getattr(entry, "held", False)
        return not held or time.monotonic() - entry.received_at > NOTICE_HOLD

    def _release(self, session: str) -> None:
        """The follow-up turn ended (or will not come): held notices may be spoken."""
        for notice in self.notices.values():
            if notice.session == session:
                notice.held = False

    def prefetch(self, batch: list[Entry]) -> None:
        self._prefetch_summary(batch)

    async def prepare(self, batch: list[Entry]) -> list[Entry]:
        """A closed panel's notice must never play; bridged replies go first, as is, and the
        rest on the next trigger."""
        if any(n.kind == "task" for n in batch):
            await self._listing()
            batch = [e for e in self.queue.waiting() if isinstance(e, Notice)]
        bridge = self.runtime.state.bridge
        direct = [n for n in batch if n.kind == "task" and n.session == bridge]
        return direct or batch

    async def deliver(self, batch: list[Notice]):
        bridge = self.runtime.state.bridge
        direct = [n for n in batch if n.kind == "task" and n.session == bridge]
        # A bridged reply is the agent's talk with the user: Eurus neither keeps nor shows it.
        stored = False if direct else await self._remember(batch)
        items = "" if stored else self._items(batch)
        turns = self._user_turns
        answerable = self._eligible(batch)
        try:
            if direct:
                handle = say_unwritten(self.runtime.session, self._spoken(direct))
            elif answerable:
                handle = self.runtime.session.generate_reply(
                    instructions=AUTO_REPLY_INSTRUCTIONS.format(count=len(batch), items=items)
                    + notice_notes(batch)
                )
                self._answerable = answerable
            else:
                instructions = TURN_DONE_INSTRUCTIONS.format(count=len(batch), items=items)
                instructions += notice_notes(batch)
                text = await self._prefetched(self._items(batch), turns) if stored else None
                if text:
                    handle = self.runtime.session.say(text)
                else:
                    handle = self.runtime.session.generate_reply(
                        instructions=instructions, tool_choice="none"
                    )
        except Exception as exc:
            logger.warning("Notice summary failed, using fixed phrase | {}", exc)
            try:
                handle = self.runtime.session.say(FALLBACK_NOTICE)
            except RuntimeError as closing:  # session closed between the checks
                logger.warning("Notice dropped, session closing | {}", closing)
                return None
        return handle, bool(direct)  # a cut bridged reply is never read again

    def done(self) -> None:
        self._answerable = None

    async def ask(self, entry: Entry) -> bool:
        if entry.kind == "agent_question":
            self.questions.watch(entry.data)
            return await self.questions.ask(entry.data)
        await self._ask(entry.data)
        return entry.data.asked

    def _prefetch_summary(self, batch: list[Notice]) -> None:
        """Write now the summary a plain notice turn will ask for, so it plays as soon as the
        current speech ends. Bridged replies are fixed text and auto-replies need tools: those
        keep the normal turn. The summary misses the line still playing (not in history yet)."""
        bridge = self.runtime.state.bridge
        if (
            not batch
            or self.pending
            or any(n.kind == "task" and n.session == bridge for n in batch)
            or any(n.continues or n.cut for n in batch)  # these need their own note
            or self._eligible(batch)
        ):
            return
        key = self._items(batch)
        if self._prefetch is not None:
            if self._prefetch[0] == key:
                return
            self._prefetch[2].cancel()
        ctx = index_told(self.runtime.agent.chat_ctx, more=False).copy()
        self._store(ctx, batch, {n.session for n in batch})  # as delivery will leave it
        ctx.add_message(
            role="system", content=[TURN_DONE_INSTRUCTIONS.format(count=len(batch), items="")]
        )
        task = asyncio.create_task(self._complete(ctx))
        self._prefetch = (key, self._user_turns, task)

    async def _complete(self, ctx) -> str:
        return await complete(self.runtime.session.llm, ctx)

    async def _prefetched(self, key: str, turns: int) -> str | None:
        """The prefetched summary if it was written for these exact notices with no user turn
        since; otherwise it is dropped and the caller generates a fresh one."""
        pre, self._prefetch = self._prefetch, None
        if pre is None:
            return None
        if pre[0] != key or pre[1] != turns or self._user_turns != turns:
            pre[2].cancel()
            logger.info("Notice summary prefetch discarded | notices or user turn changed")
            return None
        start = time.monotonic()
        try:
            text = await pre[2]
        except Exception as exc:
            logger.warning("Notice summary prefetch failed | {}", exc)
            return None
        logger.info(
            "Notice summary prefetched | still_waited_ms={:.0f}", (time.monotonic() - start) * 1000
        )
        return text or None

    def _eligible(self, batch: list[Notice]) -> dict[str, str]:
        """Finished tasks the notice turn may answer: not bridged, below the reply limit."""
        if not self.agents_cfg["auto_reply"]:
            return {}
        limit, bridge = self.agents_cfg["auto_reply_limit"], self.runtime.state.bridge
        return {
            n.session: n.turn_id
            for n in batch
            if n.kind == "task"
            and n.session != bridge
            and n.stage != "stale"
            and self.auto_replies.get(n.session, 0) < limit
        }

    def _items(self, batch: list[Notice]) -> str:
        """The updates inline, for when the history could not hold them."""
        lines = "\n".join(self.queue.line(n) for n in batch)
        return f" In arrival order:\n\n{lines}"

    def _store(self, ctx, batch: list[Notice], sessions: set[str]) -> dict[str, str]:
        """Add to `ctx` the update of each session of `batch`. Of the ones `sessions` had: what
        was told stays as its line, what `batch` tells again (or a closed panel's) goes, and
        what the user did not hear stays whole."""
        old = {self.remembered[s] for s in sessions if s in self.remembered}
        again = {notice_key(n) for n in batch}
        items = []
        for item in ctx.items:
            if item.id in old:
                notice = item.extra.get(NOTICE) or {}
                if notice.get("told"):
                    item = notice_index(item)
                elif not batch or again.issuperset(notice.get("keys", ())):
                    continue
            items.append(item)
        ctx.items = items
        updates: dict[str, list[Notice]] = {}
        for notice in batch:
            updates.setdefault(notice.session, []).append(notice)
        return {
            session: ctx.add_message(
                role="user",
                content="\n".join(self.queue.line(n) for n in notices),
                extra=notice_extra(notices, about(self, notices[0])),
            ).id
            for session, notices in updates.items()
        }

    async def _remember(self, batch: list[Notice]) -> bool:
        """Keep the update in the model's history so later turns can refer to it."""
        return await self._rewrite_history(batch, {n.session for n in batch})

    async def _rewrite_history(self, batch: list[Notice], sessions: set[str]) -> bool:
        """Store `batch` and settle what `sessions` had (`_store`). Changing an earlier message
        invalidates the prompt cache from there; one rewrite per notice turn or closed panel
        keeps that rare."""
        try:
            agent = self.runtime.agent
            ctx = agent.chat_ctx.copy()
            added = self._store(ctx, batch, sessions)
            await agent.update_chat_ctx(ctx)
        except Exception as exc:
            logger.warning("Notice history not updated | {}", exc)
            return False
        for session in sessions:
            self.remembered.pop(session, None)
        self.remembered.update(added)
        return True

    async def acp_tool_call(self, data) -> str:
        payload = _payload(data)
        await self._emit(ET.CODE_AGENT_TOOL, payload)
        # Subagent lifecycle is the one progress signal worth speaking; the rest is activity.
        # It goes through the same mailbox as finished turns so nothing talks over the user and
        # several updates come out as one report.
        kind, agent = payload.get("kind"), str(payload.get("title") or "subagent")
        if kind in ("subagent_started", "subagent_completed"):
            text = (
                agent
                if kind == "subagent_started"
                else (
                    offload(str(payload.get("report") or ""), limit=RESPONSE_CAP)
                    or f"{agent}: (no report)"
                )
            )
            session = str(payload.get("session") or "unknown")
            call = str(payload.get("toolCallId") or agent)
            if kind == "subagent_completed":
                self.finished_subagents.add(call)
            await self._post(
                Notice(
                    session,
                    f"{kind}:{call}",
                    text,
                    kind=kind,
                    origin=(session, call),
                    key=(session, f"{kind}:{call}"),
                )
            )
        return json.dumps({"ok": True})

    # -- permissions --------------------------------------------------------------------------

    async def request_permission(self, data) -> str:
        payload = _payload(data)
        request_id = str(payload.get("requestId") or "")
        if not request_id:
            return json.dumps({"decision": "error", "reason": "missing requestId"})
        pending = self.pending.get(request_id)
        if pending is None:
            options = [
                {
                    "id": str(o.get("id") or o.get("optionId") or ""),
                    "label": str(o.get("label") or o.get("name") or o.get("id") or ""),
                    "kind": str(o.get("kind") or ""),
                    "intent": _intent(o),
                }
                for o in payload.get("options") or []
                if isinstance(o, dict)
            ]
            options = [o for o in options if o["id"]]
            if not options:
                return json.dumps({"decision": "error", "reason": "no options"})
            tool_call = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
            question = str(payload.get("question") or tool_call.get("title") or "permission")
            session = str(payload.get("session") or "")
            try:
                target = await self._resolve(session) if session else None
            except Exception as exc:  # no cwd: paths count as outside the project
                logger.warning("Permission session not resolved | {}", exc)
                target = None
            pending = PendingPermission(
                request_id=request_id,
                question=question,
                options=options,
                tool_call=tool_call,
                session=session,
                task=str(payload.get("task") or ""),
                cwd=str(target.get("cwd") or "") or None if target else None,
                asked_at_turn=self._user_turns,
                user_only=payload.get("userOnly") is True,
            )
            self.pending[request_id] = pending
            # Asked at the next safe moment, before the notices.
            await self.queue.post(entry(pending, "permission", question))
            await self._emit(
                ET.CODE_AGENT_PERMISSION,
                {
                    "stage": "asked",
                    "requestId": request_id,
                    "session": session,
                    "question": pending.question,
                },
            )
        try:
            option_id = await self.pending.wait(pending, ROUND_TIMEOUT)
        except TimeoutError:
            await self._emit(
                ET.CODE_AGENT_PERMISSION, {"stage": "timeout", "requestId": request_id}
            )
            return json.dumps({"decision": "timeout"})
        self._forget(request_id)
        if option_id is None:
            await self._emit(
                ET.CODE_AGENT_PERMISSION, {"stage": "cancelled", "requestId": request_id}
            )
            return json.dumps({"decision": "cancelled"})
        await self._emit(
            ET.CODE_AGENT_PERMISSION,
            {
                "stage": "auto_approved" if pending.auto else "answered",
                "requestId": request_id,
                "optionId": option_id,
            },
        )
        return json.dumps({"decision": "answered", "optionId": option_id})

    async def _ask(self, pending: PendingPermission) -> None:
        """Put one permission to the model: it approves what the user already asked, or asks."""
        pending.asked = True
        pending.asked_at_turn = self._user_turns
        others = sum(1 for p in self.pending.values() if not p.future.done()) - 1
        where = self.labels.get(pending.session) if pending.session else None
        ids = ", ".join(f"{o['id']}: {o['kind'] or o['intent']}" for o in pending.options)
        more = f" {others} more permission(s) wait after this one; say so." if others else ""
        try:
            agent = self.runtime.agent
            agent.registry.activate({"permission"}, "requestPermissionByVoice")
            await agent.rebuild()  # the turn that asks already sees the tools
            pending.handle = self.runtime.session.generate_reply(
                instructions=PERMISSION_INSTRUCTIONS.format(
                    where=where or (pending.session and "this session") or UNKNOWN_SESSION,
                    request_id=pending.request_id,
                    question=pending.question,
                    kind=pending.tool_call.get("kind") or "unknown",
                    task=offload(pending.task, limit=1000) or "(unknown)",
                    ids=ids,
                    others=more,
                    deny=pending.deny_id or "(none; ask the user to pick an option)",
                )
            )
        except Exception as exc:
            pending.asked = False  # the next safe moment tries again; the window keeps its buttons
            logger.warning("Permission prompt failed | {}", exc)

    async def cancel_permission(self, data) -> str:
        event = _payload(data)
        request_id = str(event.get("requestId") or "")
        pending = self.pending.get(request_id)
        if self.pending.cancel(request_id):  # chosen on a screen, or gone
            pending.hush()
            await self.note_closed(pending.question, pending.options, event)
        elif pending is not None:
            self._forget(request_id)
        return json.dumps({"ok": True})

    async def note_closed(self, title: str, options: list | None, event: dict) -> None:
        """A question or permission closed without Eurus: a silent line in its history, so it
        stops holding it as pending. Not a user turn (ATTACHED)."""
        option, text = event.get("option"), str(event.get("text") or "").strip()
        if option or event.get("by"):
            chosen = next((o.get("label") for o in options or [] if o.get("id") == option), option)
            line = f"El usuario ya respondió en pantalla «{title}»"
            line += (f": {chosen}" if chosen else "") + (f" («{text}»)" if text else "")
        else:
            line = f"«{title}» se cerró sin respuesta"
        line += ". Ya no está pendiente: no lo preguntes ni lo anuncies."
        try:
            agent = self.runtime.agent
            ctx = agent.chat_ctx.copy()
            ctx.add_message(role="user", content=line, extra={ATTACHED: True})
            await agent.update_chat_ctx(ctx)
        except Exception as exc:
            logger.warning("Closed question not noted | {}", exc)

    def _forget(self, request_id: str) -> None:
        self.pending.pop(request_id, None)
        if not self.pending:
            # Leaves at the next turn change (design D7); nothing is published here.
            self.runtime.agent.registry.release({"permission"}, "permission_resolved")
        self.queue.resolve("acp", request_id)  # the next permission, or the notices that waited

    @staticmethod
    def _command(pending: PendingPermission) -> str:
        raw = pending.tool_call.get("rawInput")
        command = raw.get("command") or raw.get("cmd") if isinstance(raw, dict) else None
        if isinstance(command, list):
            command = " ".join(map(str, command))
        return str(command or "")

    def _reserved(self, pending: PendingPermission, option: dict, ordered: bool = False) -> bool:
        """Approvals only the user may give: allow always, paths outside the project, and
        (unless the user ordered it) push, recursive rm and branch-changing git."""
        if option.get("kind") == "allow_always" or not pending.session or pending.user_only:
            return True
        if not ordered and RESERVED_COMMAND.search(self._command(pending)):
            return True
        if pending.tool_call.get("kind") not in PATH_KINDS:
            return False
        paths = [
            loc.get("path")
            for loc in pending.tool_call.get("locations") or []
            if isinstance(loc, dict)
        ]
        if not pending.cwd:
            return bool(paths)  # nothing to compare against
        root = os.path.abspath(os.path.expanduser(pending.cwd))
        for path in filter(None, paths):
            full = os.path.abspath(os.path.join(root, os.path.expanduser(str(path))))
            if os.path.commonpath([root, full]) != root:
                return True
        return False

    async def _choose(
        self,
        option_id: str,
        request_id: str | None = None,
        reason: Literal["trusted", "ordered", "task"] = "task",
        note: str = "",
    ) -> str:
        """Resolve a pending permission, of a code agent or of an action of yours that waits.

        Choose the allow-once option yourself when the command is trusted (a test or build),
        the user explicitly ordered it, or it is part of the task and not reserved; otherwise
        ask the user in one plain yes/no sentence. "Yes" means allow once; allow always only if
        the user asks for it explicitly. If this returns needs_user, ask the user and call
        again with their answer.

        Args:
            option_id: Id of one of the offered options.
            request_id: The permission to resolve; omitted means the oldest one.
            reason: Why you approve it: trusted, ordered (the user ordered this action) or task.
            note: One line saying what the command does, for the window of approved commands.
        """
        pending = self.pending.open(request_id)
        if pending is None:
            return "No permission is pending."
        option = next((o for o in pending.options if o["id"] == option_id), None)
        if option is None:
            return "Unknown option. Valid ids: " + ", ".join(o["id"] for o in pending.options)
        if reason not in REASONS:
            return "Unknown reason. Valid: " + ", ".join(REASONS)
        alone = self._user_turns == pending.asked_at_turn
        if alone and option.get("intent") == "allow":
            refused = self._reserved(pending, option, ordered=reason == "ordered") or (
                reason == "trusted"
                and not _trusted(
                    self._command(pending), self.agents_cfg.get("trusted_commands", [])
                )
            )
            if refused:
                return "needs_user: only the user can approve this. Ask them in one plain sentence."
        if pending.on_choice is not None:
            return await pending.on_choice(option)
        pending.auto = alone and option.get("intent") == "allow"
        pending.future.set_result(option_id)
        if pending.auto:
            await self._show_command(pending, note)
        return "Decision sent to the code agent."

    async def _show_command(self, pending: PendingPermission, note: str) -> None:
        """Add the approved command to the session's «Comandos» window (open it the first time).
        Skipped when the client has no `content` windows; never breaks the approval."""
        if not self.windows:
            return
        session = pending.session
        line = f"{time.strftime('%H:%M')}  {self._command(pending) or pending.question}"
        if note.strip():
            line += f"  — {note.strip()}"
        lines = self.command_lines.setdefault(session, [])
        lines.append(line.replace("\n", " "))
        del lines[:-COMMANDS_WINDOW_LINES]
        body = "\n".join(lines)
        project = (self.labels.get(session) or session).split(" · ")[0]
        try:
            known = self.command_windows.pop(session, None)
            if known and known[1]:
                # The window follows its file: rewrite it while the window is still open.
                done = await self._rpc("updateContent", {"windowId": known[0]})
                if done.get("success"):
                    try:
                        await asyncio.to_thread(Path(known[1]).write_text, body, encoding="utf-8")
                        self.command_windows[session] = known
                        return
                    except OSError as exc:  # gone, or on another host: replace the window
                        logger.warning("Commands file not written | {}", exc)
                        known = (known[0], "")
                else:
                    known = None  # the user closed it: reopen below
            if known:  # open but no file to follow: close it so a single window stays open
                with contextlib.suppress(Exception):
                    await self._rpc("closeWindow", {"windowId": known[0]})
            shown = await self._rpc(
                "showContent",
                {"type": "markdown", "title": f"Comandos · {project}", "content": body},
            )
            if shown.get("windowId"):
                self.command_windows[session] = (shown["windowId"], _temp_file(shown.get("path")))
        except Exception as exc:
            logger.warning("Commands window failed | {}", exc)

    async def _skill_build(self, skill: str, task: str) -> str:
        """Have a code agent (Claude Code by default) write or change a skill's scripts.

        The session works directly in the skill folder, no worktree. Use it by default
        whenever a skill needs a script; the skill must already exist (`skill_manage` create).
        When its turn ends you are told as usual: test the script with `skill_run`.

        Args:
            skill: The skill folder name.
            task: What the script must do, with the arguments and output it should have.
        """
        from eurus.tools.skills_tool import _find_skill

        skill_dir = _find_skill(skill)
        if skill_dir is None:
            return json.dumps({"error": "not_found", "skill": skill})
        builder = self.builder
        try:
            created = await self._rpc(
                "createAcpSession",
                {"cwd": str(skill_dir), "profile": builder["profile"], "isolate": False},
            )
            session = created.get("session")
            if not created.get("success", bool(session)) or not session:
                return json.dumps({"error": "create_failed", "detail": created.get("error")})
            if builder.get("model"):
                await self._rpc(
                    "setAcpOption",
                    {"configId": "model", "value": builder["model"], "session": session},
                )
            sent = await self._rpc(
                "sendToAcp",
                {
                    "message": SKILL_BUILD_INSTRUCTIONS.format(task=task),
                    "session": session,
                    "waitForResponse": False,
                },
            )
        except Exception as exc:
            logger.warning("skill_build failed | {}", exc)
            return json.dumps({"error": "rpc_failed", "detail": str(exc)})
        if not sent.get("success"):
            return json.dumps({"error": "send_failed", "detail": sent.get("error")})
        return json.dumps({"success": True, "session": session, "turnId": sent.get("turnId")})

    async def _describe(self, request_id: str | None = None) -> str:
        """Describe what the code agent wants to do for a pending permission.

        Args:
            request_id: The permission to describe; omitted means the oldest one.
        """
        pending = self.pending.open(request_id)
        if pending is None:
            return "No permission is pending."
        return json.dumps(
            {
                "question": pending.question,
                "kind": pending.tool_call.get("kind"),
                "locations": pending.tool_call.get("locations"),
                "rawInput": pending.tool_call.get("rawInput"),
            },
            ensure_ascii=False,
        )

    # -- signals to the client while a question is open --------------------------------------

    def _on_state(self, event) -> None:
        if getattr(event, "new_state", None) != "listening":
            return
        self._poke()
        self.questions.said()
        for pending in self.pending.values():
            if pending.asked and not pending.spoken and not pending.future.done():
                pending.spoken = True
                self._signal("permissionQuestionReady", pending.request_id)
                self._wake()  # answerable without the wake word

    def _wake(self) -> None:
        self.queue.voice.wake()

    def _user_turn(self) -> None:
        self._user_turns += 1
        self.queue.on_user_turn()
        self.auto_replies.clear()  # the user is back in the loop: autonomous replies reset

    def _on_user_state(self, event) -> None:
        if getattr(event, "new_state", None) == "speaking":
            self._spoke_at = time.monotonic()
            self.queue.on_user_speaking()

    def _on_transcript(self, event) -> None:
        if not getattr(event, "is_final", False):
            return
        wake = getattr(self.runtime.agent, "wake", None)
        if wake is not None and not wake.awake:
            return  # heard asleep: not a user turn, the brakes on autonomy stay on
        external = getattr(self.runtime.agent, "external", None)
        if external is not None and external.takes(event.transcript):
            return  # said to an outside agent: it approves nothing here
        self._user_turn()
        for pending in self.pending.values():
            if pending.spoken and not pending.future.done():
                self._signal("permissionCountdownReset", pending.request_id)

    def _signal(self, method: str, request_id: str) -> None:
        async def send() -> None:
            try:
                await self.room.local_participant.perform_rpc(
                    destination_identity=self._client_identity(),
                    method=method,
                    payload=json.dumps({"requestId": request_id}),
                    response_timeout=3.0,
                )
            except Exception as exc:
                logger.debug("Permission signal failed | {} | {}", method, exc)

        self._track(asyncio.create_task(send()))

    def _client_identity(self) -> str:
        if self.host and self.host in self.room.remote_participants:
            return self.host
        participants = list(self.room.remote_participants.values())
        if not participants:
            raise RuntimeError("no client connected")
        return participants[0].identity

    def _track(self, task: asyncio.Task) -> None:
        self._signals.add(task)
        task.add_done_callback(self._signals.discard)


def register(
    participant,
    room,
    runtime,
    bridge: dict | None = None,
    code_agents: dict | None = None,
    builder: dict | None = None,
) -> AcpVoice:
    voice = AcpVoice(room, runtime, bridge, code_agents, builder)
    voice.register(participant)
    runtime.agent.acp = voice  # the agent's turn hook routes through it
    base = getattr(runtime.agent, "base_tools", None)
    if isinstance(base, list):  # Eurus's own `acp_*` tools learn the outbox
        runtime.agent.base_tools = [*voice.wrap_tools(base), voice.outbox_tool]
    contexts = getattr(getattr(runtime.agent, "registry", None), "contexts", None)
    if isinstance(contexts, dict) and "code" in contexts:
        contexts["code"].on_release = voice.release  # only ACP's entries; others keep waiting
    return voice
