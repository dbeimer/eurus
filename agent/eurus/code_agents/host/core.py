"""The ACP host's shared state: clients, sessions, pending requests and end-of-turn notices.

One asyncio loop owns it, so plain functions that don't await are atomic.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from eurus.code_agents.host import store
from eurus.code_agents.host.acp import Conn, Replay, dig


def dir() -> Path:
    return Path(store.home()) / ".eurus"


def socket_path() -> Path:
    return dir() / "acp.sock"


def state_file() -> Path:
    return dir() / "code-agents.json"


def eurus_mcp_file() -> Path:
    return dir() / "eurus-mcp.json"


def now_ms() -> int:
    return time.time_ns() // 1_000_000


class HostError(Exception):
    """An op failed: answered as `{req, error}`."""


@dataclass(eq=False)
class Client:
    writer: asyncio.StreamWriter
    voice: bool = False
    questions: bool = False  # it shows question cards; older clients take all for permissions

    def send(self, line: str) -> None:
        if not self.writer.is_closing():
            self.writer.write(line.encode() + b"\n")


@dataclass(eq=False)
class Pending:
    """Something an agent waits on: a permission (answer = optionId) or a file write (answer =
    the final text). None rejects."""

    request: dict
    proposed: str | None
    reply: asyncio.Future


@dataclass(eq=False)
class Session:
    id: str
    profile: dict = field(default_factory=dict)
    cwd: str = ""
    worktree: str | None = None
    default: bool = False
    hidden: bool = False
    title: str | None = None
    gen: int = 0
    conn: Conn | None = None
    session_id: str | None = None
    capabilities: dict = field(default_factory=dict)
    init: dict | None = None
    options: dict | None = None
    model_option: str | None = None
    instructed: bool = False
    commands: list = field(default_factory=list)
    plan: list | None = None
    replay: Replay = field(default_factory=Replay)
    busy: bool = False
    # Another client (Warp, a terminal) is in a turn of this agent session: seen in its
    # transcript, no prompts until it ends. `tail`: [agent session id, file, offset, own until].
    external: bool = False
    external_at: float = 0.0
    tail: list | None = None
    failed: bool = False
    starting: bool = False
    # [turnId, final text so far]
    turn: list | None = None
    # `(messageId,)` of the text being written; None when the next one starts a block of its own.
    writing: tuple | None = None
    last_task: str = ""
    last_stop: object = None
    cancelled: bool = False
    viewers: set = field(default_factory=set)  # {(client, sub)}
    # Who sent the turn in progress: it already drew its own bubble.
    origin: tuple | None = None
    # Subagents seen per toolCallId: [name, report announced].
    subagents: dict = field(default_factory=dict)
    # Calls the user did not approve, toolCallId → "rejected" | "cancelled": the agent ends them
    # as failed.
    refused: dict = field(default_factory=dict)
    llm: bool = False
    llm_mcp: list = field(default_factory=list)
    llm_skills: str | None = None
    llm_tuning: dict = field(default_factory=dict)
    mcp_off: list = field(default_factory=list)  # names of shared MCP servers it goes without
    # "task" (analysis of a task, write-protected), "code", "routine" (until somebody goes on with
    # it once it ran) or None (a plain session).
    kind: str | None = None
    # What a routine may do while it runs alone: "read" (an `llm` session with nothing of the
    # agent's own), or a working session that asks the user ("ask") or not ("auto").
    level: str = "read"
    routine: str | None = None  # the routine that started it, also once the user goes on with it
    task: str | None = None  # "<project>/<id>"
    writable: list = field(default_factory=list)  # task sessions: the only folders it writes
    protected: list = field(default_factory=list)  # extra roots the client asks to protect
    deny: list = field(default_factory=list)  # every protected root, as last applied
    # The open question that pauses it (a `request` of kind "question"), saved across restarts.
    question: dict | None = None
    question_count: int = 0
    # Answers given while it could not take them, `{message, turn}`: they go with its next turn.
    held: list = field(default_factory=list)
    # Coding sessions: the criteria marked done in this turn, and the line still being written.
    marks: list = field(default_factory=list)
    line: str = ""
    since: float = 0.0  # when the turn in progress began
    # What its turns took since the last notice, `acp.spent`: the next one carries it.
    spent: dict = field(default_factory=dict)
    loading: bool = False  # `session/load` is replaying history: nothing in it is new work

    def running(self) -> bool:
        """In a turn or, a routine's, between two: its engine is a viewer `llm` until it ends."""
        engine = self.kind == "routine" and any(sub == "llm" for _, sub in self.viewers)
        return self.busy or self.external or engine

    def connected(self) -> bool:
        return self.conn is not None and self.session_id is not None

    def init_state(self) -> dict | None:
        """The panel's initialization result with the options as they are now."""
        if not isinstance(self.init, dict):
            return None
        return {**self.init, **(self.options or {}), "sessionId": self.session_id}

    def model(self) -> str | None:
        m = dig(self.options, "models", "currentModelId")
        return m if isinstance(m, str) else None


class Core:
    def __init__(self) -> None:
        self.sessions: dict[str, Session] = {}
        self.order: list[str] = []
        self.pending: dict[str, Pending] = {}
        self.clients: dict[int, Client] = {}
        self.next_client = 0
        # Voice clients in connection order; notices go to the newest.
        self.voices: list[int] = []
        # End-of-turn notices until a voice client acknowledges them: [notice, sent to].
        self.notices: list[list] = []
        self.active: str | None = None
        self.eurus_mcp: dict | None = None
        self.gen = 0
        self.counter = 0
        self.releasing: set[str] = set()
        # `prompt` callers waiting for the end of their turn, by turnId.
        self.waiters: dict[str, asyncio.Future] = {}
        self.persisting = True
        # Saved sessions a restart has not loaded yet, by id: `persist` keeps writing them.
        self.restoring: dict[str, dict] = {}

    def send(self, client: int, msg: dict) -> None:
        if c := self.clients.get(client):
            c.send(json.dumps(msg))

    def broadcast(self, msg: dict) -> None:
        line = json.dumps(msg)
        for c in list(self.clients.values()):
            c.send(line)

    def ask(self, msg: dict) -> None:
        """To the clients that know question cards."""
        line = json.dumps(msg)
        for c in list(self.clients.values()):
            if c.questions:
                c.send(line)

    def to_viewers(self, s: Session | str | None, msg: dict, skip: tuple | None = None) -> None:
        """To every viewer of a session (each `(client, sub)` gets its own copy), except `skip`."""
        if isinstance(s, str):
            s = self.sessions.get(s)
        if s is None:
            return
        for v in list(s.viewers):
            if v != skip:
                self.send(v[0], {**msg, "id": s.id, "sub": v[1]})

    def changed(self) -> None:
        """The list changed (created, ended, busy, plan, waiting): clients re-read it."""
        self.broadcast({"ev": "sessions"})
        self.persist()

    def post_notice(self, notice: dict) -> None:
        self.counter += 1
        notice["key"] = f"n{now_ms()}-{self.counter}"
        self.notices.append([notice, None])
        self.flush_notices()

    def drop_notices(self, session: str) -> None:
        self.notices = [n for n in self.notices if n[0].get("session") != session]

    def flush_notices(self) -> None:
        """Unsent notices go to the newest voice client; it acknowledges each with `ack`."""
        if not self.voices:
            return
        to = self.voices[-1]
        for n in self.notices:
            if n[1] is None:
                n[1] = to
                self.send(to, {"ev": "notice", "notice": n[0]})

    # ── Persist ─────────────────────────────────────────────────────────────

    def announce_mcp(self, entry: dict) -> None:
        self.eurus_mcp = entry
        if not self.persisting:
            return
        try:
            eurus_mcp_file().write_text(json.dumps(entry, ensure_ascii=False))
        except OSError:
            pass

    def recall_mcp(self) -> None:
        if self.eurus_mcp is not None:
            return
        try:
            entry = json.loads(eurus_mcp_file().read_text())
        except (OSError, ValueError):
            return
        self.eurus_mcp = entry if isinstance(entry, dict) else None

    def persist(self) -> None:
        """Open sessions, so a restarted host loads them again."""
        if not self.persisting:
            return
        listed = [
            saved(s)
            for s in (self.sessions.get(i) for i in self.order)
            if s is not None and (not s.starting or s.session_id is not None)
        ]
        have = {e["id"] for e in listed}
        listed += [p for i, p in self.restoring.items() if i not in have]
        path = state_file()
        tmp = path.with_suffix(".json.tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps({"sessions": listed}, indent=2, ensure_ascii=False))
            tmp.replace(path)
        except OSError:
            pass


def saved(s: Session) -> dict:
    return {
        "id": s.id, "profileId": s.profile.get("id"), "cwd": s.cwd, "worktree": s.worktree,
        "sessionId": s.session_id, "model": s.model(), "default": s.default, "hidden": s.hidden,
        "title": s.title, "busy": s.busy, "llm": s.llm, "tuning": s.llm_tuning,
        # A routine's servers end with its run: none to come back to.
        "mcpServers": s.llm_mcp[:1] if s.llm and s.kind != "routine" else None,
        "mcpOff": s.mcp_off,
        "skills": s.llm_skills,
        "kind": s.kind, "level": s.level, "routine": s.routine, "task": s.task,
        "writable": s.writable, "protected": s.protected,
        "question": s.question, "held": s.held,
    }  # fmt: skip


def conversations_file() -> Path:
    return dir() / "task-conversations.json"


# ponytail: the newest ones; an older one would open as a plain session, but Claude Code deletes
# its conversations after 30 days and this covers more than that of 8 routines, 6 times a day.
ROUTINES_KEPT = 1500


def task_conversations() -> dict:
    """Agent session id → how it must be opened again. Kept after its session ends, so a task's
    or a routine's conversation is never loaded without its limits."""
    try:
        data = json.loads(conversations_file().read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def remember_conversation(s: Session) -> None:
    """A task's conversation while it is protected (once it writes the code it is a plain one),
    and the one of a routine that only reads until somebody goes on with it."""
    data = task_conversations()
    if s.kind == "task" and s.session_id:
        data[s.session_id] = {
            "task": s.task, "cwd": s.cwd, "writable": s.writable, "protected": s.protected,
        }  # fmt: skip
    elif s.kind == "routine" and s.level == "read" and s.session_id:
        data[s.session_id] = {
            "kind": "routine", "cwd": s.cwd, "routine": s.routine, "title": s.title,
        }  # fmt: skip
        for old in [k for k, v in data.items() if v.get("kind") == "routine"][:-ROUTINES_KEPT]:
            del data[old]
    elif data.pop(s.session_id, None) is None:
        return
    path = conversations_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False))
    tmp.replace(path)


CORE = Core()
