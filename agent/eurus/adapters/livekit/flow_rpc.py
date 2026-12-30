"""Motor de flujos (design D4): corre cada turno de etapa, consulta al juez y aplica
``flows.step``. Las ejecuciones viven en memoria del worker y no se reanudan al reiniciarlo.

Cada ejecución deja su historial en ``<runs_dir>/<id>.jsonl`` (mensajes enviados, salidas,
comprobaciones, veredictos crudos del juez y el estado tras cada cambio), para la ventana y
para depurar después de reiniciar el worker.

Ejecutores: ``acp`` (sesión del cliente vía ``AcpVoice``: el fin de turno llega por
``acpResponse`` y entra por ``on_turn``) y ``llm`` (tarea del motor, sin tools por ahora).
``shell`` corre un comando. La ventana «Flujos» usa los RPC ``flow*`` y el atributo
``eurus.flows`` (design D9).
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import fcntl
import gzip
import json
import os
import re
import shutil
import time
import uuid
from collections.abc import Awaitable, Callable, Coroutine
from pathlib import Path
from typing import Any, Literal

from livekit.agents import RunContext, function_tool, llm
from livekit.agents.llm import ChatContext
from livekit.agents.llm.utils import prepare_function_arguments
from loguru import logger

from eurus.adapters import flow_file
from eurus.adapters.livekit.factory import build_llm, provider_available
from eurus.adapters.livekit.judging import run_commands
from eurus.adapters.livekit.judging import verdict as judge_verdict
from eurus.adapters.livekit.llm_text import complete as llm_complete
from eurus.adapters.livekit.proactive import TextSource
from eurus.application import event_types as ET
from eurus.application import flows as F
from eurus.application.mailbox import Drop, Keep, Merge
from eurus.application.proactive import Entry
from eurus.config.paths import FLOWS_DIR

ACTIVE = ("running", "paused")
CHECK_TIMEOUT = 300
SHELL_TIMEOUT = 300
SEEN_TURNS = 200
# Paths the agent cites (absolute, ~/... or relative like openspec/x/tasks.md); the judge gets
# their real content from disk. `~` alone is no path: "~1 KB" made expanduser raise.
_PATH = re.compile(r"(?<![\w:/.~-])(?:~/|/|[\w.-]+/)[^\s`'\"()<>\[\]|]+")
# Agents cite their deliverable instead of pasting it, so the judge must see enough of it.
EVIDENCE_FILES, EVIDENCE_CHARS = 3, 20000
RECORD_CHARS = 20000  # per text field in the run history
PAST_RUNS = 50  # runs from disk the window lists
EURUS_HISTORY = 40  # voice messages the `eurus` block reads
RPC_LIMIT = 14000  # bytes: LiveKit caps an RPC payload at 15 KiB
STAGE_CHARS, HISTORY_CHARS = 1500, 800  # per text in flowRun; the file on disk keeps all
RESTORE_MAX_AGE = 24 * 3600  # ponytail: fixed; a setting if someone keeps runs paused longer


def file_evidence(output: str, cwd: str | None = None, since: float = 0.0) -> str:
    """Content of the files the output cites, read from disk, for the judge (it has no tools).
    The judge may be a remote provider, so only files under the run's ``cwd`` or written
    during the run (``since``) are read, never hidden ones (``~/.ssh``, ``.env``). A cited file
    that does not exist is reported as such."""
    root = Path(cwd).resolve() if cwd else None
    blocks: list[str] = []
    for raw in dict.fromkeys(m.rstrip(".,;:") for m in _PATH.findall(output)):
        path = Path(raw).expanduser()
        if not path.is_absolute():
            if root is None:
                continue
            path = root / path
        try:
            if path.is_file():
                real = path.resolve()
                inside = root is not None and real.is_relative_to(root)
                hidden = any(part.startswith(".") for part in real.parts)
                if hidden or not (inside or real.stat().st_mtime >= since > 0):
                    continue
                blocks.append(f"--- {raw} ({real.stat().st_size} bytes) ---\n{_read_clipped(real)}")
            elif path.parent.is_dir() and path.suffix:
                blocks.append(f"--- {raw}: NOT FOUND on disk ---")
        except (OSError, ValueError):
            continue  # unreadable, too long a name…: not evidence
        if len(blocks) >= EVIDENCE_FILES:
            break
    return "\n\n".join(blocks)


def _read_clipped(path: Path) -> str:
    """Head and tail of a file without reading all of it (a cited log may be huge)."""
    half = EVIDENCE_CHARS // 2
    size = path.stat().st_size
    with path.open("rb") as f:
        if size <= EVIDENCE_CHARS * 4:  # bytes ≥ chars: small enough to clip as text
            return F.clip(f.read().decode("utf-8", errors="replace"), EVIDENCE_CHARS)
        head = f.read(half * 4).decode("utf-8", errors="replace")[:half]
        f.seek(-half * 4, 2)
        tail = f.read().decode("utf-8", errors="replace")[-half:]
    return f"{head}\n[… archivo de {size} bytes, recortado …]\n{tail}"


async def chat_with_tools(model: Any, ctx: ChatContext, tools: list) -> tuple[str, list]:
    """One model step: its text and the tool calls it asked for."""
    async with model.chat(chat_ctx=ctx, tools=tools) as stream:
        collected = await stream.collect()
    return collected.text.strip(), list(collected.tool_calls)


class FlowError(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code, self.detail = code, detail


Notice = Callable[[F.Run, str], Awaitable[None] | None]


class _NoSpeech:
    """Stand-in speech handle: a flow stage calls tools outside any voice turn."""

    num_steps = 1


class _NoSession:
    _global_run_state = None


ENDS = ("flow_finished", "flow_cancelled")


class FlowSource(TextSource):
    """How the queue speaks a flow's notices: the same instruction and format as any source;
    the run is the subject and the origin."""

    def __init__(self, runtime, engine: FlowEngine) -> None:
        super().__init__(runtime)
        self.engine = engine

    def merge(self, old: Entry, new: Entry) -> Merge:
        """The end (or cancel) of a run makes its pause obsolete."""
        if new.kind in ENDS and old.kind == "flow_paused":
            return Merge(new, obsolete=True)
        return super().merge(old, new)

    def contradicts(self, playing: Entry, new: Entry) -> bool:
        return new.kind in ENDS and playing.kind == "flow_paused"

    async def check(self, entry: Entry):
        """A pause notice holds only while the run is still paused."""
        run = self.engine.runs.get(str(entry.subject))
        if entry.kind == "flow_paused" and (run is None or run.status != "paused"):
            return Drop()
        return Keep()

    def topic(self, entry: Entry) -> str | None:
        return entry.data.get("topic") if isinstance(entry.data, dict) else None

    def name(self, entry: Entry) -> str | None:
        return entry.data.get("name") if isinstance(entry.data, dict) else None

    def open_subjects(self) -> set:
        return {r.id for r in self.engine.runs.values() if r.status in ACTIVE}


class FlowEngine:
    def __init__(
        self,
        *,
        voice=None,
        emit: Callable[[str, dict], Awaitable[None]] | None = None,
        voice_llm: Callable[[], Any] | None = None,
        judge: dict[str, str] | None = None,
        on_notice: Notice | None = None,
        known_tools: Callable[[], set[str]] | None = None,
        flows_dir: Path = FLOWS_DIR,
        llm_for: Callable[[str, str | None], Awaitable[Any]] = build_llm,
        complete: Callable[[Any, ChatContext], Awaitable[str]] = llm_complete,
        available: Callable[[str], bool] = provider_available,
        tool_source: Callable[[], dict[str, Any]] | None = None,
        tool_session: Callable[[], Any] | None = None,
        chat: Callable[[Any, ChatContext, list], Awaitable[tuple[str, list]]] = chat_with_tools,
        publish: Callable[[dict[str, str]], Awaitable[None]] | None = None,
        runs_dir: Path | None = None,
    ):
        self.voice = voice  # AcpVoice; None sin cliente con `acp`
        self.runs: dict[str, F.Run] = {}
        self.tasks = None
        self._emit_fn, self._voice_llm, self._judge = emit, voice_llm, judge
        self._on_notice, self._known_tools, self.flows_dir = on_notice, known_tools, flows_dir
        self._llm_for, self._complete, self._available = llm_for, complete, available
        # Tools for `llm` stages: the same objects the voice publishes (agent.candidates()).
        self._tool_source, self._tool_session, self._chat = tool_source, tool_session, chat
        self._llms: dict[tuple[str, str | None], Any] = {}
        self._histories: dict[tuple[str, str], ChatContext] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._sessions: dict[str, str] = {}  # sesión ACP → ejecución
        self._current: dict[str, str] = {}  # ejecución → sesión de la etapa acp en curso
        self._opened: dict[tuple[str, str], str] = {}  # (ejecución, perfil) → sesión (`shared`)
        self._own: dict[tuple[str, str], str] = {}  # (ejecución, etapa) → su sesión (`new`)
        self._models: dict[str, str | None] = {}  # sesión creada por el flujo → modelo aplicado
        self._waiting: dict[str, str] = {}  # sesión → mensaje del flujo que espera en el outbox
        self._started: dict[str, float] = {}  # ejecución → inicio (evidencia escrita después)
        self._queued: set[str] = set()  # sesiones cuyo mensaje espera en el outbox
        self._seen: dict[tuple[str, str], None] = {}  # turnos ya evaluados (reenvíos)
        # sesión → último turno que el motor no evaluó (el usuario habló directo con el agente)
        self._direct: dict[str, str] = {}
        # (ejecución, etapa) que ya trabajó y estrena sesión (cerrada, nueva o adoptada): su
        # próximo envío lleva el mensaje completo de la etapa, no solo la continuación.
        self._rebrief: set[tuple[str, str]] = set()
        self.tools = [
            function_tool(self._tool_run, name="flow_run"),
            function_tool(self._tool_flow, name="flow"),
            function_tool(self._tool_manage, name="flow_manage"),  # `admin` context
        ]
        self._asked: dict[str, tuple[tuple[str, ...], int]] = {}  # flow → (commands, user turn)
        self._publish = publish  # participant attributes (`eurus.flows` for the window)
        self.rev = 0
        self._check_log: dict[str, list[dict]] = {}  # ejecución → última pasada de checks
        self.runs_dir = runs_dir  # historial por ejecución; None no guarda nada (tests)
        # ejecución → candado `<id>.lock`: cada conexión tiene su motor y su proceso; el candado
        # dice a las demás que esta ejecución vive aquí (el sistema lo suelta si el proceso muere).
        self._locks: dict[str, Any] = {}

    # ─── Archivos ────────────────────────────────────────────────────────────

    def load(self) -> dict[str, tuple[F.Flow | None, list[str], Path]]:
        """Flujos del directorio por nombre (el de la carpeta si el archivo no se lee)."""
        tools = self._known_tools() if self._known_tools else None
        out: dict[str, tuple[F.Flow | None, list[str], Path]] = {}
        for path in sorted(self.flows_dir.glob("*/FLOW.md")):
            try:
                flow, errors = flow_file.parse(path.read_text(encoding="utf-8"), tools)
            except OSError as exc:
                flow, errors = None, [f"archivo: {exc}"]
            out[flow.name if flow else path.parent.name] = (flow, errors, path)
        return out

    # ─── Dueño de cada ejecución ─────────────────────────────────────────────

    def _claim(self, run_id: str) -> bool:
        """Takes the run's lock; False if another live engine holds it."""
        if self.runs_dir is None or run_id in self._locks:
            return True
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        f = (self.runs_dir / f"{run_id}.lock").open("a")
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            f.close()
            return False
        self._locks[run_id] = f
        return True

    def _held_elsewhere(self, run_id: str) -> bool:
        """Another engine (the desktop's call, say) runs it right now."""
        if self.runs_dir is None or run_id in self._locks or run_id in self.runs:
            return False
        path = self.runs_dir / f"{run_id}.lock"
        if not path.exists():
            return False
        with path.open("a") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(f, fcntl.LOCK_UN)
        return False

    def _release(self, run_id: str) -> None:
        f = self._locks.pop(run_id, None)
        if f is not None:
            with contextlib.suppress(OSError):
                (self.runs_dir / f"{run_id}.lock").unlink()
            f.close()

    def close(self) -> None:
        """The call ends: its runs are free for whoever connects next to restore."""
        for run_id in list(self._locks):
            f = self._locks.pop(run_id)
            f.close()

    # ─── Control ─────────────────────────────────────────────────────────────

    async def launch(
        self,
        flow: F.Flow,
        inputs: dict[str, Any],
        *,
        session: str | None = None,
        cwd: str | None = None,
        stage: str | None = None,
        note: str = "",
        use: str | None = None,  # an open session that does the first stage (a task's code)
    ) -> F.Run:
        if stage and stage not in flow.stages:
            raise FlowError("unknown_stage", f"{stage}; etapas: {', '.join(flow.stages)}")
        if missing := F.missing_inputs(flow, inputs):
            raise FlowError("missing_input", ", ".join(missing))
        cwd = cwd or flow.cwd or None  # the flow's own folder, set in its FLOW.md
        if cwd and not Path(cwd).expanduser().is_dir():
            raise FlowError("invalid_cwd", cwd)
        stages = list(flow.stages.values())
        if any(s.run == "acp" for s in stages) and (self.voice is None or self.voice.host is None):
            raise FlowError("no_acp_client")
        judge = flow.judge or self._judge
        judged = any(s.run == "judge" for s in stages)  # only a drawn `judge` stage calls one
        if judged and judge is None and self._voice_llm is None:
            raise FlowError("no_judge")
        providers = {s.provider for s in stages if s.run == "llm"}
        for provider in providers | ({judge["provider"]} if judge and judged else set()):
            if not self._available(provider):
                raise FlowError("provider_unavailable", provider)
        if any(s.run == "acp" and s.session == "current" for s in stages):
            target = await self.voice._resolve(session)
            if target is None:
                raise FlowError("no_session", session or "")
            session = str(target.get("session"))
            cwd = cwd or str(target.get("cwd") or "") or None
        if not cwd and self.voice is not None and self.voice.host is not None:
            target = await self.voice._resolve(None)  # the active panel's folder
            cwd = str((target or {}).get("cwd") or "") or None
        # Runs that touch files never fall back to home in silence (runs b78691, e07697 ran
        # their checks in ~): without a folder they do not start.
        if not cwd and any(s.run in ("acp", "shell") or s.checks for s in stages):
            raise FlowError("no_cwd", flow.name)
        if session and self._run_of(session, ACTIVE) is not None:
            raise FlowError("session_busy", session)
        cwd = str(Path(cwd).expanduser()) if cwd else os.path.expanduser("~")
        run = F.new_run(flow, inputs, cwd, uuid.uuid4().hex[:6], session, stage)
        self._claim(run.id)
        self.runs[run.id] = run
        self._started[run.id] = time.time()
        if session:
            self._sessions[session] = run.id
        if use:
            self._keep_session(run, flow.stages[run.stage], use, None)
        logger.info("flow launched | run={} flow={} session={}", run.id, flow.name, session)
        self._record(run, "launched", inputs=inputs, cwd=run.cwd, session=session)
        message = f"{F.stage_message(flow.stages[run.stage], run)}\n\n{note}".strip()
        await self._act(run, F.Action("start_stage", message, run.stage))
        return run

    def find(self, run_id: str | None = None, session: str | None = None) -> F.Run:
        """Por id; sin id, la única no terminada o la de ``session``."""
        if run_id:
            if run_id not in self.runs:
                raise FlowError("unknown_run", run_id)
            return self.runs[run_id]
        live = [r for r in self.runs.values() if r.status in ACTIVE]
        if len(live) == 1:
            return live[0]
        run = self._run_of(session, ACTIVE) if session else None
        if run is None:
            raise FlowError("no_run" if not live else "ambiguous_run")
        return run

    async def pause(self, run_id: str, reason: str = "pausada por el usuario") -> F.Run:
        run = self.find(run_id)
        if run.status == "running":
            run.status, run.reason = "paused", reason
            await self._stop(run)
            await self._event(run)
        return run

    async def resume(self, run_id: str, message: str = "", fresh: bool = False) -> F.Run:
        """Continue a paused run. `fresh`: the stage leaves its session for a new one (e.g. one
        opened before an MCP was authorized); a running run goes through `goto` to that stage."""
        run = self.find(run_id)
        task = self._tasks.get(run.id)
        if task and not task.done():
            raise FlowError("turn_in_progress", run.id)
        if fresh and run.status == "running":
            return await self.goto(run.id, run.stage, message, fresh=True)
        if fresh:
            await self._renew(run, run.flow.stages[run.stage])
        action = F.resume(run, message)
        if action.kind == "ignore":
            return run
        session = self._current.get(run.id)
        busy = run.flow.stages[run.stage].run == "acp" and session and await self._busy(session)
        if busy and not message:
            await self._event(run)  # un turno sigue en curso: su fin se evalúa
            return run
        if session and not message and session in self._direct:
            # The user worked it out with the agent directly: its last answer is the stage's
            # turn (listo → next stage), not a "Continúa" that costs one more round (29307b).
            await self._event(run)
            await self._guarded(run, run.stage, self._after_turn(run, self._direct.pop(session)))
            return run
        # Busy with a message: it waits in the outbox and replaces the turn in flight, whose end
        # is not judged (`takes`), so what the user resolved always reaches the agent.
        await self._act(run, action)
        return run

    async def goto(self, run_id: str, stage_id: str, note: str = "", fresh: bool = False) -> F.Run:
        """Straight to ``stage_id`` (Eurus, on the user's word): what is in flight stops.
        `fresh`: the target stage starts in a new session instead of the one it had."""
        run = self.find(run_id)
        if stage_id not in run.flow.stages:
            raise FlowError("unknown_stage", f"{stage_id}; etapas: {', '.join(run.flow.stages)}")
        if run.status not in ACTIVE:
            raise FlowError("not_active", run.id)
        await self._stop(run)
        session = self._current.get(run.id)
        output = self._direct.pop(session, "") if session else ""
        target = run.flow.stages[stage_id]
        if fresh:
            # The current session's turn is stopped by the busy check below; another one's here.
            await self._renew(run, target, cancel=self._stage_session(run, target) != session)
        if (
            session
            and run.flow.stages[run.stage].run == "acp"
            and self._stage_session(run, target) != session
            and await self._busy(session)
        ):
            # Run 6fd428: launched at spec and sent to build, spec kept working and its answer
            # reached Eurus as a normal notice. Its turn stops; its cancel no longer pauses the
            # run, which leaves that session now.
            self._current.pop(run.id, None)
            await self.voice._rpc("cancelAcp", {"session": session})
        await self._act(run, F.goto(run, stage_id, note, output))
        return run

    async def adopt(self, run_id: str, session: str, stage_id: str | None = None) -> F.Run:
        """Tie a stage (the current one by default) to a session opened outside the flow. Nothing
        is sent: the next `resume` continues there, with the stage's whole message."""
        run = self.find(run_id)
        if run.status not in ACTIVE:
            raise FlowError("not_active", run.id)
        stage_id = stage_id or run.stage
        if stage_id not in run.flow.stages:
            raise FlowError("unknown_stage", f"{stage_id}; etapas: {', '.join(run.flow.stages)}")
        stage = run.flow.stages[stage_id]
        if stage.run != "acp":
            raise FlowError("not_acp_stage", stage_id)
        if self.voice is None or await self.voice._resolve(session) is None:
            raise FlowError("unknown_session", session)
        owner = self.runs.get(self._sessions.get(session, ""))
        if owner is not None and owner is not run and owner.status in ACTIVE:
            raise FlowError("session_in_use", owner.id)
        old = self._stage_session(run, stage)
        if old == session:
            return run
        if old:
            self._forget(run, old)
        self._keep_session(run, stage, session, None)
        self._sessions[session] = run.id
        self._record(
            run,
            "session",
            stage=stage_id,
            scope=stage.session,
            agent=stage.agent,
            session=session,
            model=None,
            adopted=True,
        )
        if stage_id in run.stages:
            self._rebrief.add((run.id, stage_id))
        if stage_id == run.stage:
            self._current[run.id] = session
        await self._event(run)
        return run

    async def cancel(self, run_id: str) -> F.Run:
        run = self.find(run_id)
        if run.status in ACTIVE:
            run.status = "cancelled"
            await self._stop(run)
            await self._event(run)
            await self._end(run)
        return run

    async def add_criterion(self, run_id: str, text: str) -> F.Run:
        run = self.find(run_id)
        F.add_criterion(run, text)
        await self._event(run)
        return run

    async def wait(self, run_id: str) -> F.Run:
        """Espera las tareas del motor (etapas ``llm``) hasta que la ejecución se detenga."""
        while (task := self._tasks.get(run_id)) is not None and not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                if not task.cancelled():  # the waiter itself was cancelled
                    raise
        return self.runs[run_id]

    # ─── Ganchos de AcpVoice ─────────────────────────────────────────────────

    def is_active(self, run_id: str) -> bool:
        """The run still runs: a paused or finished one has no message left to deliver."""
        run = self.runs.get(run_id)
        return run is not None and run.status == "running"

    def takes(self, session: str, turn_id: str = "") -> bool:
        """El fin de turno de esta sesión es de una etapa en curso: lo evalúa el motor."""
        run = self._run_of(session, self._statuses(turn_id))
        return (
            run is not None
            and run.flow.stages[run.stage].run == "acp"
            and self._current.get(run.id) == session
            and session not in self._queued
        )

    async def on_turn(self, session: str, turn_id: str, text: str) -> None:
        if (session, turn_id) in self._seen or not self.takes(session, turn_id):
            return
        self._seen[(session, turn_id)] = None
        if len(self._seen) > SEEN_TURNS:
            del self._seen[next(iter(self._seen))]
        run = self._run_of(session, self._statuses(turn_id))
        if run.status == "paused":  # the answer to what paused it
            run.status, run.reason = "running", ""
        await self._guarded(run, run.stage, self._after_turn(run, text))

    @staticmethod
    def _statuses(turn_id: str) -> tuple[str, ...]:
        answered = turn_id.startswith(F.ANSWER_TURN)
        return ("running", "paused") if answered else ("running",)

    def heard(self, session: str, text: str) -> None:
        """A finished turn the engine does not evaluate (the user wrote to the agent directly):
        kept for a resume or a `goto` to read instead of asking again."""
        if session in self._sessions:
            self._direct[session] = text

    def delivered(self, session: str) -> None:
        """El outbox de la sesión salió: el siguiente fin de turno ya es de la etapa."""
        self._queued.discard(session)
        self._waiting.pop(session, None)

    async def interrupt(self, session: str, reason: str) -> None:
        """El usuario intervino en la sesión (cancelar, puente, texto directo): pausa sin juez
        y sin anuncio."""
        run = self._run_of(session, ("running",))
        # Only the session of the acp stage in flight: an earlier stage's panel is history.
        if (
            run is not None
            and self._current.get(run.id) == session
            and run.flow.stages[run.stage].run == "acp"
        ):
            run.status, run.reason = "paused", reason
            logger.info("flow paused by user | run={} reason={}", run.id, reason)
            await self._event(run)

    def live(self) -> list[str]:
        """Las ejecuciones en curso o en pausa para el estado vivo, una línea cada una."""
        return [F.note(r) for r in self.runs.values() if r.status in ("running", "paused")]

    async def closed(self, open_ids: set) -> None:
        """A closed session pauses its stage (if in flight) and is forgotten, on disk too: the
        next resume or goto opens a new one instead of sending to the dead one."""
        for session in list(self._sessions):
            if session not in open_ids:
                run = self.runs.get(self._sessions[session])
                await self.interrupt(session, "sesión cerrada")
                if run is not None:
                    self._forget(run, session)

    # ─── Bucle ───────────────────────────────────────────────────────────────

    async def _act(self, run: F.Run, action: F.Action) -> None:
        self._record(run, "action", action=action.kind, message=action.message, turns=run.turns)
        await self._event(run)
        if action.kind in ("finish", "pause"):
            await self._notify(run, action)
            if action.kind == "finish":
                await self._end(run)
            return
        if action.kind == "ignore":
            return
        stage = run.flow.stages[run.stage]
        if stage.run in ("llm", "eurus"):
            work = self._llm_task(run, stage, action.message)
        elif stage.run == "judge":
            work = self._judge_task(run, stage)
        elif stage.run == "shell":
            # Always its own command: a resumed shell stage reruns it, never a continuation text.
            work = self._shell_task(run, stage, F.render(stage.command, run))
        else:
            await self._send_acp(run, stage, action.message)
            return
        task = asyncio.create_task(self._guarded(run, stage.id, work))
        task.add_done_callback(lambda _: work.close())  # cancelled before it started: no leak
        self._tasks[run.id] = task

    async def _guarded(self, run: F.Run, stage_id: str, work: Coroutine[Any, Any, None]) -> None:
        """Any error in a turn's handling pauses the run with it: never `running` with nothing
        in flight."""
        try:
            await work
        except Exception as exc:
            logger.exception("flow stage failed | run={} stage={}", run.id, stage_id)
            if run.status == "running":
                run.status, run.reason = "paused", f"la etapa {stage_id} falló: {exc}"
                await self._act(run, F.Action("pause", run.reason, stage_id))

    async def _stop(self, run: F.Run) -> None:
        """Paused or cancelled: the engine's task stops (an llm tool loop, a shell command) and a
        message still waiting in the outbox is taken back."""
        task = self._tasks.pop(run.id, None)
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()
        session = self._current.get(run.id)
        if session and session in self._waiting and self.voice is not None:
            await self.voice.outbox.withdraw(run.id)  # the message still waiting never goes
            self._waiting.pop(session, None)
            self._queued.discard(session)

    async def _end(self, run: F.Run) -> None:
        """Finished or cancelled: per-run state goes (llm histories, sessions, checks); the
        history on disk keeps the details. What users queued for its sessions goes out now."""
        self._tasks.pop(run.id, None)
        self._release(run.id)
        self._check_log.pop(run.id, None)
        self._started.pop(run.id, None)
        self._current.pop(run.id, None)
        for key in [k for k in self._histories if k[0] == run.id]:
            del self._histories[key]
        for table in (self._opened, self._own):
            for key in [k for k in table if k[0] == run.id]:
                del table[key]
        self._rebrief = {k for k in self._rebrief if k[0] != run.id}
        sessions = [s for s, r in self._sessions.items() if r == run.id]
        for session in sessions:
            del self._sessions[session]
            self._queued.discard(session)
            self._waiting.pop(session, None)
            self._models.pop(session, None)
            self._direct.pop(session, None)
            if self.voice is not None:
                await self.voice._flush(session)

    async def _after_turn(self, run: F.Run, output: str) -> None:
        if run.status != "running":  # pausada o cancelada durante el turno
            return
        stage = run.flow.stages[run.stage]
        self._record(run, "output", text=output)
        failure = await self._checks(run, stage)
        if run.status != "running":  # a check the shell cannot run paused it
            return
        if failure is not None:
            outcome = F.Outcome(output, check_failure=failure)
        else:  # no hidden judge: the agent's own status line moves the flow
            outcome = F.Outcome(output, verdict=F.status_verdict(output))
        action = F.step(run, outcome)
        verdict = outcome.verdict
        if action.kind == "pause" and verdict is not None and verdict.verdict == "question":
            await self._ask_user(run, stage, run.feedback or verdict.reason)
        logger.info(
            "flow step | run={} stage={} action={} turns={} feedback={}",
            run.id,
            stage.id,
            action.kind,
            run.turns,
            (run.feedback or "")[:120],
        )
        await self._act(run, action)

    async def _ask_user(self, run: F.Run, stage: F.Stage, doubt: str) -> None:
        """A doubt for the user in a code agent stage: the same question card any session
        raises. A session already paused keeps its own."""
        session = self._current.get(run.id)
        core = getattr(self.voice, "core", None)
        if stage.run != "acp" or stage.on_question not in (None, "user") or not session:
            return
        if core is None:
            return
        card = {"kind": "input", "title": f"Duda de la etapa {stage.id}", "detail": doubt}
        try:
            await core.call("question", id=session, card=card, turnId=f"flow-{run.id}")
        except Exception as exc:
            logger.warning("flow question not raised | run={} | {}", run.id, exc)

    async def _answer_waiting(self, session: str, message: str) -> bool:
        """An `eurus` stage answered the doubt of a paused session. False when only the user
        may (the host refuses) or it was not an answer."""
        questions = getattr(self.voice, "questions", None)
        if questions is None or not message.startswith(F.EURUS_ANSWER):
            return False
        asked = next((p for p in questions.open.waiting() if p.session == session), None)
        if asked is None:
            return False
        result = await self.voice.core.call(
            "respond", request=asked.request_id, by="eurus", text=message, source="el flujo"
        )
        return bool(result.get("ok"))

    async def _llm_task(self, run: F.Run, stage: F.Stage, message: str) -> None:
        try:
            output = await self._llm_turn(run, stage, message)
        except Exception as exc:
            logger.exception("flow llm turn failed | run={} stage={}", run.id, stage.id)
            run.status, run.reason = "paused", f"la etapa {stage.id} falló: {exc}"
            await self._act(run, F.Action("pause", run.reason, stage.id))
            return
        await self._after_turn(run, output)

    async def _judge_task(self, run: F.Run, stage: F.Stage) -> None:
        """A `judge` stage: its criteria against the previous stage's output; nothing is sent."""
        source = F.judged_stage(run, stage)  # its declared input, else the stage before
        output = run.stages[source].output if source in run.stages else ""
        failure = await self._checks(run, stage)
        if run.status != "running":
            return
        if failure is not None:
            outcome = F.Outcome(failure, check_failure=failure)
        else:
            verdict = await self._verdict(run, output)
            if run.status != "running":
                return
            outcome = F.Outcome(verdict.reason, verdict=verdict)
        action = F.step(run, outcome)
        logger.info("flow judge stage | run={} stage={} action={}", run.id, stage.id, action.kind)
        await self._act(run, action)

    async def _shell_task(self, run: F.Run, stage: F.Stage, command: str) -> None:
        """A `shell` stage: exit 0 is done with its output, anything else blocked; no judge."""
        from eurus.tools.terminal_tool import _shell

        try:
            code, output = await _shell(command, SHELL_TIMEOUT, run.cwd)
        except TimeoutError:
            code, output = -1, f"tiempo límite de {SHELL_TIMEOUT} s agotado"
        except Exception as exc:
            code, output = -1, str(exc)
        output = output.strip()
        if run.status != "running":
            return
        if code == 0:
            for criterion in run.current.criteria:
                criterion.met = True
            verdict = F.Verdict("done", "", judged=False)
        else:
            tail = output[-F.CHECK_OUTPUT_LIMIT :]
            verdict = F.Verdict(
                "blocked", f"`{command}` salió con código {code}:\n{tail}", judged=False
            )
        logger.info("flow shell | run={} stage={} code={}", run.id, stage.id, code)
        self._record(run, "output", text=output, command=command, code=code)
        await self._act(run, F.step(run, F.Outcome(output, verdict=verdict)))

    async def _llm(self, provider: str, model: str | None) -> Any:
        key = (provider, model)
        if key not in self._llms:
            self._llms[key] = await self._llm_for(provider, model)
        return self._llms[key]

    async def _llm_turn(self, run: F.Run, stage: F.Stage, message: str) -> str:
        """One turn: the model runs until it stops asking for tools or hits `max_steps`. An
        `eurus` stage is Eurus itself: its voice model, its block's instructions and what it
        talked about with the user."""
        key = (run.id, stage.id)
        if key not in self._histories:
            self._histories[key] = (
                self._eurus_context(run, stage) if stage.run == "eurus" else ChatContext.empty()
            )
        ctx = self._histories[key]
        ctx.add_message(role="user", content=message)
        if stage.run == "eurus":
            model = self._voice_llm() if self._voice_llm else None
            if model is None:
                raise RuntimeError("Eurus no está conectado para responder")
        else:
            model = await self._llm(stage.provider, stage.model)
        if not stage.tools:
            text = await self._complete(model, ctx)
            ctx.add_message(role="assistant", content=text)
            return text
        published = self._tool_source() if self._tool_source else {}
        allowed = {n: published[n] for n in stage.tools if n in published}
        text = ""
        for _ in range(stage.max_steps):
            text, calls = await self._chat(model, ctx, list(allowed.values()))
            if not calls:
                ctx.add_message(role="assistant", content=text)
                return text
            for call in calls:
                fc = llm.FunctionCall(
                    call_id=call.call_id, name=call.name, arguments=call.arguments
                )
                ctx.items.append(fc)
                output, failed = await self._call_tool(allowed, fc)
                logger.info(
                    "flow llm tool | run={} stage={} tool={} error={}",
                    run.id,
                    stage.id,
                    fc.name,
                    failed,
                )
                ctx.items.append(
                    llm.FunctionCallOutput(
                        call_id=fc.call_id, name=fc.name, output=output, is_error=failed
                    )
                )
        note = f"[la etapa agotó sus {stage.max_steps} pasos de tools]"
        ctx.add_message(role="assistant", content=f"{text}\n{note}".strip())
        return f"{text}\n{note}".strip()

    def _eurus_context(self, run: F.Run, stage: F.Stage) -> ChatContext:
        """The `eurus` block's start: its instructions and Eurus's recent talk with the user
        (as text: the voice history's tool items would not pair up here)."""
        ctx = ChatContext.empty()
        ctx.add_message(role="system", content=F.render(stage.prompt, run).strip())
        session = self._tool_session() if self._tool_session else None
        history = getattr(session, "history", None)
        lines = []
        for item in (getattr(history, "items", None) or [])[-EURUS_HISTORY:]:
            text = (
                getattr(item, "text_content", None)
                if getattr(item, "type", "") == "message"
                else None
            )
            if text and item.role in ("user", "assistant"):
                lines.append(
                    f"{'usuario' if item.role == 'user' else 'Eurus'}: {F.clip(text, 800)}"
                )
        if lines:
            ctx.add_message(
                role="user", content="Tu conversación reciente con el usuario:\n" + "\n".join(lines)
            )
            ctx.add_message(role="assistant", content="Entendido.")
        return ctx

    async def _call_tool(self, allowed: dict[str, Any], call: llm.FunctionCall) -> tuple[str, bool]:
        """Run one tool the stage allows, with a RunContext on the voice session (task 3.1:
        tools work outside a voice turn; no speech handle is needed)."""
        tool = allowed.get(call.name)
        if tool is None:
            return (
                f"Tool '{call.name}' is not enabled in this stage. Use: {', '.join(allowed)}.",
                True,
            )
        session = self._tool_session() if self._tool_session else None
        ctx = RunContext(
            session=session if session is not None else _NoSession(),
            speech_handle=_NoSpeech(),
            function_call=call,
        )
        try:
            args, kwargs = prepare_function_arguments(
                fnc=tool, json_arguments=call.arguments, call_ctx=ctx
            )
            return str(await tool(*args, **kwargs)), False
        except Exception as exc:
            return f"error: {exc}", True

    def _stage_session(self, run: F.Run, stage: F.Stage) -> str | None:
        """The session a stage already has: `new` one per stage (its retries go back to it),
        `shared` one per agent profile, `current` the user's."""
        if stage.session == "shared":
            return self._opened.get((run.id, stage.agent or ""))
        if stage.session == "new":
            return self._own.get((run.id, stage.id))
        return run.session

    def _keep_session(self, run: F.Run, stage: F.Stage, session: str, model: str | None) -> None:
        if stage.session == "shared":
            self._opened[(run.id, stage.agent or "")] = session
        elif stage.session == "new":
            self._own[(run.id, stage.id)] = session
        else:
            run.session = session  # `current`: what `_stage_session` reads
        self._models[session] = model

    def _unbind(self, run: F.Run, session: str) -> None:
        """No stage of the run uses `session` any more; the ones that worked there and have no
        session now get their whole message with the next one."""
        for table in (self._opened, self._own):
            for key in [k for k, s in table.items() if k[0] == run.id and s == session]:
                del table[key]
        if run.session == session:
            run.session = None
        for sid, stage in run.flow.stages.items():
            if stage.run == "acp" and sid in run.stages and self._stage_session(run, stage) is None:
                self._rebrief.add((run.id, sid))

    def _forget(self, run: F.Run, session: str) -> None:
        """The run leaves `session` (closed, replaced, adopted over), in memory and on disk."""
        self._unbind(run, session)
        if self._current.get(run.id) == session:
            self._current.pop(run.id)
        self._sessions.pop(session, None)
        self._models.pop(session, None)
        self._direct.pop(session, None)
        self._waiting.pop(session, None)
        self._queued.discard(session)
        self._record(run, "session_forgotten", session=session)

    async def _renew(self, run: F.Run, stage: F.Stage, cancel: bool = True) -> None:
        """The stage leaves its session for a new one; a turn still running there stops."""
        old = self._stage_session(run, stage)
        if not old:
            return
        busy = cancel and stage.run == "acp" and await self._busy(old)
        self._forget(run, old)  # before the cancel: its end must not pause the run
        if busy:
            await self.voice._rpc("cancelAcp", {"session": old})

    async def _gone(self, session: str) -> bool:
        try:
            return self.voice is not None and await self.voice._resolve(session) is None
        except Exception:
            return False

    async def _send_acp(
        self, run: F.Run, stage: F.Stage, message: str, retried: bool = False
    ) -> None:
        voice = self.voice
        session = had = self._stage_session(run, stage)
        if (run.id, stage.id) in self._rebrief:
            full = F.stage_message(stage, run)
            if not message.startswith(full):
                message = f"{full}\n\n{message}".strip()
        try:
            if session is None:
                # Created empty, then sent like any stage turn: a message passed here would go
                # as a voice turn (the agent answers in 1-3 spoken sentences, no evidence).
                payload = {"cwd": run.cwd, "isolate": False}
                if stage.agent:
                    payload["profile"] = stage.agent
                if stage.model:  # only for a session the flow creates; `current` is the user's
                    payload["model"] = stage.model
                created = await voice._rpc("createAcpSession", payload)
                session = created.get("session")
                if not created.get("success", bool(session)) or not session:
                    raise RuntimeError(created.get("error") or "createAcpSession falló")
                session = str(session)
                self._keep_session(run, stage, session, stage.model)
                # On disk too: after a restart the stage goes back to this same session.
                self._record(
                    run,
                    "session",
                    stage=stage.id,
                    scope=stage.session,
                    agent=stage.agent,
                    session=session,
                    model=stage.model,
                )
            elif stage.session == "shared" and stage.model not in (None, self._models.get(session)):
                # A shared session keeps its model; each stage applies the one it declares.
                await voice._rpc(
                    "setAcpOption", {"configId": "model", "value": stage.model, "session": session}
                )
                self._models[session] = stage.model
                self._record(
                    run,
                    "session",
                    stage=stage.id,
                    scope=stage.session,
                    agent=stage.agent,
                    session=session,
                    model=stage.model,
                )
            # `flow-`: the client skips the voice tag, so the agent's final message is the
            # stage's output, not a spoken summary the judge must reject.
            code = await voice.send(
                session, message, turn_id=f"flow-{run.id}-{uuid.uuid4().hex[:6]}", run=run.id
            )
            if code == "waiting" and await self._answer_waiting(session, message):
                code = "sent"
        except Exception as exc:
            logger.warning("flow acp send failed | run={} | {}", run.id, exc)
            code = "error"
        if code == "error":
            if had and not retried and await self._gone(had):
                # Closed before the engine heard of it: a new session, not a paused run.
                self._forget(run, had)
                await self._send_acp(run, stage, message, retried=True)
                return
            run.status, run.reason = "paused", f"no se pudo enviar a la etapa {stage.id}"
            await self._act(run, F.Action("pause", run.reason, stage.id))
            return
        if code == "waiting":  # paused on its question: the user answers, nothing failed
            self._sessions[session] = run.id
            self._current[run.id] = session
            run.status, run.reason = "paused", f"la etapa {stage.id} espera tu respuesta"
            await self._act(run, F.Action("pause", run.reason, stage.id))
            return
        self._rebrief.discard((run.id, stage.id))
        previous = self._current.get(run.id)
        self._direct.pop(session, None)  # the stage's own turn comes next
        self._sessions[session] = run.id
        self._current[run.id] = session
        if code == "queued":
            self._queued.add(session)
            self._waiting[session] = message
        if previous and previous != session:
            await voice._flush(previous)  # what the user queued there waited for this stage

    async def _busy(self, session: str) -> bool:
        target = await self.voice._resolve(session) if self.voice is not None else None
        return bool(target and target.get("busy"))

    async def _checks(self, run: F.Run, stage: F.Stage) -> str | None:
        log = self._check_log[run.id] = []
        commands = (F.render(c, run) for c in stage.checks)
        async for command, code, output in run_commands(commands, run.cwd, CHECK_TIMEOUT):
            tail = output[-F.CHECK_OUTPUT_LIMIT :]
            log.append({"command": command, "code": code, "output": tail})
            self._record(run, "check", command=command, code=code, output=tail)
            if code is not None and F.unrunnable(code, output):
                # Not the agent's to fix (run d19958: a sentence as `test`, 16 turns lost).
                run.status = "paused"
                run.reason = (
                    f"la comprobación `{F.clip(command, 120)}` no es un comando: "
                    "corrige esa entrada del flujo y vuelve a lanzarlo"
                )
                await self._act(run, F.Action("pause", run.reason, stage.id))
                return None
            if code != 0:
                return F.check_feedback(command, code if code is not None else -1, output)
        return None

    async def _verdict(self, run: F.Run, output: str) -> F.Verdict:
        verdict, raw = await judge_verdict(
            spec=run.flow.judge or self._judge,
            llm_for=self._llm,
            complete=self._complete,
            voice_llm=self._voice_llm,
            prompt=F.judge_prompt(run, output),
            criteria=len(run.current.criteria),
            evidence=file_evidence(output, run.cwd, self._started.get(run.id, 0.0)),
            label=f"run={run.id}",
        )
        if raw is None:
            return verdict
        if verdict.failed:  # whole reply: the history and the log must show why it was unreadable
            logger.warning("flow judge unreadable | run={} raw={!r}", run.id, raw)
        else:
            logger.info("flow judge | run={} verdict={} raw={}", run.id, verdict.verdict, raw[:300])
        self._record(
            run,
            "judge",
            verdict=verdict.verdict,
            reason=verdict.reason,
            failed=verdict.failed,
            raw=raw,
        )
        return verdict

    # ─── Avisos y eventos ────────────────────────────────────────────────────

    def _brief(self, run: F.Run) -> dict:
        criteria = F.pursued(run)
        return {
            "run": run.id,
            "flow": run.flow.name,
            "stage": run.stage,
            "status": run.status,
            "turn": run.turns,
            "met": sum(c.met for c in criteria),
            "total": len(criteria),
            # What tells a task that this run is its own: the sessions its stages use.
            "sessions": sorted(
                {s for t in (self._own, self._opened) for k, s in t.items() if k[0] == run.id}
                | ({run.session} if run.session else set())
            ),
        }

    def _record(self, run: F.Run, kind: str, **data: Any) -> None:
        """One line of the run's history on disk; a write failure never stops the run."""
        if self.runs_dir is None:
            return
        for key, value in data.items():
            if isinstance(value, str) and len(value) > RECORD_CHARS:
                data[key] = value[:RECORD_CHARS] + f"… [{len(value) - RECORD_CHARS} caracteres más]"
        line = {"t": time.time(), "type": kind, "flow": run.flow.name, "stage": run.stage, **data}
        try:
            self.runs_dir.mkdir(parents=True, exist_ok=True)
            with (self.runs_dir / f"{run.id}.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")
        except OSError as exc:
            logger.warning("flow history not written | run={} | {}", run.id, exc)

    def _history(self, run_id: str) -> list[dict]:
        """The run's history lines, oldest first ([] without a file)."""
        if self.runs_dir is None or not F._ID.fullmatch(run_id):
            return []
        try:
            text = (self.runs_dir / f"{run_id}.jsonl").read_text(encoding="utf-8")
        except OSError:
            return []
        out = []
        for line in text.splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue  # a line cut by a crash
        return out

    def _past(self, run_id: str) -> dict | None:
        """Last saved state of a run this worker does not hold. Another live engine's run keeps
        its status (that engine writes each change); one nobody holds was cut: `lost`."""
        states = [h for h in self._history(run_id) if h.get("type") == "state"]
        if not states:
            return None
        detail = dict(states[-1]["detail"])
        if detail.get("status") in ACTIVE and not self._held_elsewhere(run_id):
            detail["status"] = "lost"
        return detail

    async def restore(self) -> list[F.Run]:
        """Runs an earlier worker left running or paused come back paused, each stage tied to
        the session it had, and the user is told: resuming goes on in those same sessions."""
        if self.runs_dir is None or not self.runs_dir.is_dir():
            return []
        flows = self.load()
        files = sorted(self.runs_dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)
        restored = []
        for path in files[-PAST_RUNS:]:
            if path.stem in self.runs:
                continue
            if self._held_elsewhere(path.stem):  # alive in another call: not ours to pause
                logger.info("flow live elsewhere | run={}", path.stem)
                continue
            history = self._history(path.stem)
            states = [h["detail"] for h in history if h.get("type") == "state"]
            if not states or states[-1].get("status") not in ACTIVE:
                continue
            # Each restart writes a pause, so age counts from the last real work: a run
            # untouched that long is abandoned and stays `lost` in the list.
            worked = [
                h.get("t", 0)
                for h in history
                if h.get("type") != "state" and h.get("action") != "pause"
            ]
            if worked and time.time() - max(worked) > RESTORE_MAX_AGE:
                continue
            detail = states[-1]
            flow = flows.get(str(detail.get("flow")), (None,))[0]
            if flow is None or detail.get("stage") not in flow.stages:
                continue  # the flow file is gone or changed: it stays `lost` in the list
            if not self._claim(path.stem):  # another call restored it first
                continue
            run = F.Run(
                id=path.stem,
                flow=flow,
                inputs=detail.get("inputs") or {},
                cwd=detail.get("cwd") or os.path.expanduser("~"),
                session=detail.get("session"),
                status="paused",
                stage=detail["stage"],
                turns=detail.get("turn") or 0,
                feedback=detail.get("feedback") or "",
                trail=list(detail.get("trail") or []),
                added=dict(detail.get("added") or {}),
                decisions=list(detail.get("decisions") or []),
                asker=str(detail.get("asker") or ""),
            )
            for sid, st in (detail.get("stages") or {}).items():
                if sid not in flow.stages:
                    continue
                check = st.get("output_check")
                run.stages[sid] = F.StageState(
                    sid,
                    turns=st.get("turns") or 0,
                    output=st.get("output") or "",
                    criteria=[
                        F.Criterion(c["text"], c["met"], c["reason"]) for c in st["criteria"]
                    ],
                    output_check=(check["met"], check["reason"]) if check else None,
                )
            if run.stage not in run.stages:
                self._release(run.id)
                continue
            for h in history:
                if h.get("type") == "session" and h.get("stage") in flow.stages:
                    stage = flow.stages[h["stage"]]
                    self._keep_session(run, stage, h["session"], h.get("model"))
                    self._sessions[h["session"]] = run.id
                elif h.get("type") == "session_forgotten" and h.get("session"):
                    self._unbind(run, h["session"])
                    self._sessions.pop(h["session"], None)
            if run.session:
                self._sessions[run.session] = run.id
            stage = flow.stages[run.stage]
            if stage.run == "acp" and (session := self._stage_session(run, stage)):
                self._current[run.id] = session
            # already paused: its own reason (blocked, needs the user…) is still the one that holds
            run.reason = (
                detail.get("reason")
                if detail.get("status") == "paused" and detail.get("reason")
                else f"Eurus se reinició en la etapa {run.stage}; "
                "al reanudar sigue en la misma sesión"
            )
            self.runs[run.id] = run
            self._started[run.id] = time.time()
            logger.info("flow restored | run={} stage={}", run.id, run.stage)
            await self._act(run, F.Action("pause", run.reason, run.stage))
            restored.append(run)
        return restored

    async def _event(self, run: F.Run) -> None:
        self._record(run, "state", detail=self._detail(run))
        await self._push()
        if self._emit_fn is None:
            return
        try:
            await self._emit_fn(ET.FLOW_RUN, self._brief(run))
        except Exception as exc:
            logger.debug("FLOW_RUN not emitted | {}", exc)

    async def _push(self) -> None:
        """Something changed (a run or a file): `rev` goes up and the window re-reads."""
        self.rev += 1
        if self._publish is None:
            return
        runs = [self._brief(r) for r in self.runs.values() if r.status in ACTIVE]
        value = json.dumps({"rev": self.rev, "runs": runs}, ensure_ascii=False)
        try:
            await self._publish({"eurus.flows": value})
        except Exception as exc:
            logger.debug("eurus.flows attribute failed | {}", exc)

    async def _notify(self, run: F.Run, action: F.Action) -> None:
        if action.kind == "finish":
            text = f"terminado en {run.turns} turnos.\n{F.summary(run)}"
        else:
            text = f"en pausa en la etapa {run.stage}: {action.message}"
        if self._on_notice is not None:
            text = f"[flujo {run.flow.name} · {run.id}] {text}"
            result = self._on_notice(run, text)
            if asyncio.iscoroutine(result):
                await result
            return
        if self.voice is None:
            return
        queue = self.voice.queue
        if "flow" not in queue.sources:
            queue.sources["flow"] = FlowSource(self.voice.runtime, self)
        kind = "flow_finished" if action.kind == "finish" else "flow_paused"
        data = {"name": f"flujo {run.flow.name}", "topic": f"{run.flow.name} · {run.stage}"}
        await self.voice._enter("acp_notice")  # the notice may be the first thing the user sees
        await queue.post(
            Entry(
                "flow",
                kind,
                (run.id, f"{kind}:{run.turns}"),
                text,
                subject=run.id,
                origin=(run.id,),
                data=data,
            )
        )
        session = self._current.get(run.id) or run.session or "unknown"
        if session != "unknown":
            await self.voice._flush(session)  # lo que el usuario dejó esperando sale ahora

    def _run_of(self, session: str | None, statuses: tuple[str, ...]) -> F.Run | None:
        run = self.runs.get(self._sessions.get(session or "", ""))
        return run if run is not None and run.status in statuses else None

    # ─── Tools de voz (D8) ───────────────────────────────────────────────────

    def _touch(self, run_id: str) -> None:
        """The user addressed this run through a tool: its notices are in focus."""
        queue = getattr(self.voice, "queue", None)
        if queue is not None and hasattr(queue, "touch"):
            queue.touch(run_id)

    async def _tool_run(
        self,
        flow: str,
        inputs: str,
        session: str | None = None,
        cwd: str | None = None,
        stage: str | None = None,
        note: str | None = None,
        task: str | None = None,
    ) -> str:
        """Launch a flow, only after planning it with the user and their explicit confirmation.

        Args:
            flow: Flow name, as listed by `flow` list.
            inputs: JSON object with every input of the flow, e.g. {"objective": "...",
                "criteria": ["...", "..."]}; list inputs take a JSON array.
            session: Code agent session for `session: current` stages; omitted means the
                active panel.
            cwd: Working folder; omitted means the flow's own `cwd`, else the session's or
                the active panel's folder. Never ask the user for it.
            stage: Stage to start at when earlier ones are already done (e.g. "build" for a
                spec that exists); omitted means the flow's first stage. Never launch and then
                `goto`: the first stage would start working for nothing.
            note: With `stage`, what it needs from the skipped stages (e.g. the spec's name
                and path), sent with its message.
            task: The task this run belongs to (ref, id or words of its title): a flow is big
                work, so it always lives in a task. Reuse an open one or `task` add it first.
        """
        if self.tasks is not None and (refused := self.tasks.require_for_flow(task)):
            return json.dumps(refused, ensure_ascii=False)
        found = self.load().get(flow)
        if found is None:
            return json.dumps({"error": "unknown_flow", "flow": flow})
        if found[0] is None:
            return json.dumps({"error": "invalid_flow", "errors": found[1]}, ensure_ascii=False)
        try:
            values = json.loads(inputs or "{}")
        except ValueError:
            return json.dumps({"error": "invalid_inputs", "detail": "inputs must be JSON"})
        if not isinstance(values, dict):
            return json.dumps({"error": "invalid_inputs", "detail": "inputs must be an object"})
        try:
            run = await self.launch(
                found[0], values, session=session, cwd=cwd, stage=stage, note=note or ""
            )
        except FlowError as exc:
            return json.dumps({"error": exc.code, "detail": exc.detail}, ensure_ascii=False)
        if self.tasks is not None:
            self.tasks.attach_run_to(task, run.id)
        self._touch(run.id)
        return json.dumps({"success": True, "run": run.id, "note": F.note(run)}, ensure_ascii=False)

    async def _tool_flow(
        self,
        action: Literal["list", "status", "add", "pause", "resume", "goto", "cancel", "adopt"],
        run: str | None = None,
        criterion: str | None = None,
        stage: str | None = None,
        session: str | None = None,
        fresh: bool = False,
    ) -> str:
        """List the flows, or check or control a flow run.

        Args:
            action: "list" (every flow: description, inputs, stages and planning guide; invalid ones
                with their errors), "status" (stage, turns and each criterion with the judge's
                reason), "add" (a criterion for the current stage), "pause", "resume" (same stage:
                reads the agent's answer if the user talked to it directly, else sends the
                continuation), "goto" (straight to `stage`, stopping what is in flight) or "cancel".
                When the user wants another phase ("continue with the implementation", "pass it to
                review"), use "goto" to that stage: never "resume" with that text, which sends it to
                the current stage. "adopt" ties a stage (`stage`, default the current one) to a
                session the user opened outside the flow (`session`, default the active one); then
                "resume" to go on there.
            run: Run id; omitted means the only unfinished run or the active session's.
            criterion: Text of the new criterion for "add"; for "resume" or "goto", what the
                user decided, sent to the stage (and put above the criteria for the judge).
            stage: Target stage id for "goto" or "adopt" (as in the flow's `stages`).
            session: Session id for "adopt".
            fresh: For "resume" or "goto": the stage starts in a new session instead of the
                one it had (it cannot use a tool authorized after it opened, or it went wrong).
        """
        if action == "list":
            return await self._tool_list()
        active = None
        wants_active = not session if action == "adopt" else not run
        if wants_active and self.voice is not None and self.voice.host is not None:
            target = await self.voice._resolve(None)
            active = str(target.get("session")) if target else None
        try:
            if action == "adopt":
                if not (session or active):
                    return json.dumps({"error": "missing_session"})
                found = self.find(run)
                await self.adopt(found.id, session or active, stage)
                self._touch(found.id)
                return json.dumps({"run": found.id, "status": F.summary(found)}, ensure_ascii=False)
            found = self.find(run, active)
            if action == "add":
                if not criterion:
                    return json.dumps({"error": "missing_criterion"})
                await self.add_criterion(found.id, criterion)
            elif action == "pause":
                await self.pause(found.id)
            elif action == "resume":
                await self.resume(found.id, criterion or "", fresh)
            elif action == "goto":
                if not stage:
                    return json.dumps({"error": "missing_stage"})
                await self.goto(found.id, stage, criterion or "", fresh)
            elif action == "cancel":
                await self.cancel(found.id)
        except FlowError as exc:
            return json.dumps({"error": exc.code, "detail": exc.detail}, ensure_ascii=False)
        self._touch(found.id)
        return json.dumps({"run": found.id, "status": F.summary(found)}, ensure_ascii=False)

    async def _tool_manage(
        self,
        action: Literal["create", "update", "delete", "view"],
        name: str,
        content: str = "",
        confirmed: bool = False,
    ) -> str:
        """Create, update, delete or view a flow (its full FLOW.md). Writes are validated: an
        invalid flow is rejected with its errors and the file does not change.

        Before saving a flow that runs commands (`run: shell`, `checks`) or enables the
        `terminal` tool, read those commands to the user and wait for their yes; the first
        call answers `needs_confirmation` with the list, and after the user's yes call again
        with confirmed=true. `goal` can be updated but not deleted.

        Args:
            action: "create", "update" (full rewrite; "view" first), "delete" or "view".
            name: Flow folder name, equal to the `name` in its frontmatter.
            content: The full FLOW.md (YAML frontmatter + planning guide) for create/update.
            confirmed: True only after the user said yes to the commands just read to them.
        """
        from eurus.tools.recall_tool import offload
        from eurus.tools.skills_tool import user_turns

        if not F._ID.fullmatch(name or ""):
            return json.dumps({"error": "invalid_name", "detail": name})
        path = self.flows_dir / name / "FLOW.md"
        exists = path.is_file()
        if action == "view":
            if not exists:
                return json.dumps({"error": "unknown_flow", "flow": name})
            return offload(path.read_text(encoding="utf-8"), limit=1500)
        if action == "delete":
            if name == "goal":
                return json.dumps({"error": "protected", "detail": "goal no se puede borrar"})
            if not exists:
                return json.dumps({"error": "unknown_flow", "flow": name})
            shutil.rmtree(path.parent)
            logger.info("flow_manage delete | flow={}", name)
            await self._push()
            return json.dumps({"success": True, "deleted": name})
        if action not in ("create", "update"):
            return json.dumps({"error": "unknown_action", "detail": action})
        if action == "create" and exists:
            return json.dumps({"error": "exists", "detail": f"{name}: usa update"})
        if action == "update" and not exists:
            return json.dumps({"error": "unknown_flow", "flow": name})
        tools = self._known_tools() if self._known_tools else None
        flow, errors = flow_file.parse(content or "", tools)
        if flow is not None and flow.name != name:
            errors = [f"name: debe ser '{name}' (no '{flow.name}')"]
        if errors:
            return json.dumps({"error": "invalid_flow", "errors": errors}, ensure_ascii=False)
        before: set[str] = set()
        if exists:
            old, _ = flow_file.parse(path.read_text(encoding="utf-8"))
            before = set(F.commands(old)) if old else set()
        new = tuple(c for c in F.commands(flow) if c not in before)
        if new:
            asked = self._asked.get(name)
            if not (confirmed and asked and asked[0] == new and user_turns() > asked[1]):
                self._asked[name] = (new, user_turns())
                return json.dumps(
                    {"error": "needs_confirmation", "commands": list(new)}, ensure_ascii=False
                )
        self._asked.pop(name, None)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        logger.info("flow_manage {} | flow={}", action, name)
        await self._push()
        return json.dumps({"success": True, action: name})

    async def _tool_list(self) -> str:
        """List the flows: name, description, inputs, stages and planning guide; invalid ones
        with their errors (file and field)."""
        valid, invalid = [], []
        for name, (flow, errors, path) in self.load().items():
            if flow is None:
                invalid.append({"name": name, "file": str(path), "errors": errors})
                continue
            valid.append(
                {
                    "name": flow.name,
                    "description": flow.description,
                    "inputs": {
                        k: {"required": v.required, "list": v.list} for k, v in flow.inputs.items()
                    },
                    "stages": [f"{s.id} ({s.run})" for s in flow.stages.values()],
                    "guide": flow.guide,
                }
            )
        result = {"flows": valid, **({"invalid": invalid} if invalid else {})}
        # ponytail: never offloaded; a clipped list hides flows from the model
        return json.dumps(result, ensure_ascii=False)

    # ─── Ventana «Flujos» (D9) ───────────────────────────────────────────────

    def register(self, participant) -> None:
        for name, handler in (
            ("flowList", self.rpc_list),
            ("flowGet", self.rpc_get),
            ("flowSave", self.rpc_save),
            ("flowDelete", self.rpc_delete),
            ("flowOptions", self.rpc_options),
            ("flowRuns", self.rpc_runs),
            ("flowRun", self.rpc_run),
            ("flowAction", self.rpc_action),
        ):
            participant.register_rpc_method(name, _json_rpc(handler))

    async def rpc_list(self, payload: dict) -> dict:
        flows = []
        for name, (flow, errors, _path) in self.load().items():
            flows.append(
                {
                    "name": name,
                    "description": flow.description if flow else "",
                    "stages": len(flow.stages) if flow else 0,
                    "errors": _by_field(errors),
                }
            )
        return {"rev": self.rev, "flows": flows}

    async def rpc_get(self, payload: dict) -> dict:
        found = self.load().get(str(payload.get("name") or ""))
        if found is None:
            return {"error": "unknown_flow"}
        _flow, errors, path = found
        content = path.read_text(encoding="utf-8")
        parts = F.split_frontmatter(content)
        return {
            "name": path.parent.name,
            "path": str(path),
            "content": content,
            "data": flow_file.frontmatter(content),
            "guide": parts[1].strip() if parts else "",
            "errors": _by_field(errors),
            "rev": self.rev,
        }

    async def rpc_save(self, payload: dict) -> dict:
        """Validate and write; an invalid flow writes nothing and returns errors by field.
        The window shows every command in its inspector, so no voice confirmation here."""
        name, data = str(payload.get("name") or ""), payload.get("data")
        if not F._ID.fullmatch(name):
            return {"error": "invalid_name", "errors": {"name": "minúsculas, números, '-' o '_'"}}
        if not isinstance(data, dict):
            return {"error": "invalid_flow", "errors": {"frontmatter": "debe ser un mapa"}}
        content = flow_file.dump(data, str(payload.get("guide") or ""))
        tools = self._known_tools() if self._known_tools else None
        flow, errors = flow_file.parse(content, tools)
        if flow is not None and flow.name != name:
            errors = [f"name: debe ser '{name}' (no '{flow.name}')"]
        if errors:
            return {"error": "invalid_flow", "errors": _by_field(errors)}
        path = self.flows_dir / name / "FLOW.md"
        if payload.get("create") and path.exists():
            return {"error": "exists", "errors": {"name": f"ya existe un flujo '{name}'"}}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        logger.info("flowSave | flow={}", name)
        await self._push()
        return {"success": True, "name": name, "rev": self.rev}

    async def rpc_delete(self, payload: dict) -> dict:
        return json.loads(await self._tool_manage("delete", str(payload.get("name") or "")))

    async def rpc_options(self, payload: dict) -> dict:
        profiles: list[str] = []
        if self.voice is not None and self.voice.host is not None:
            try:
                profiles = list((await self.voice._rpc("getAcpOptions", {})).get("profiles") or [])
            except Exception as exc:
                logger.debug("getAcpOptions failed | {}", exc)
        from eurus.adapters.livekit.factory import _CREDENTIALS

        providers = [p for p in _CREDENTIALS if self._available(p)]
        tools = sorted(self._known_tools()) if self._known_tools else []
        return {
            "runners": list(F.RUNNERS),
            "sessions": list(F.SESSIONS),
            "profiles": profiles,
            "providers": providers,
            "tools": tools,
        }

    async def rpc_runs(self, payload: dict) -> dict:
        """This worker's runs, after the most recent ones saved by earlier workers."""
        past: list[dict] = []
        if self.runs_dir is not None and self.runs_dir.is_dir():
            files = sorted(self.runs_dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)
            for path in files[-PAST_RUNS:]:
                if path.stem not in self.runs and (detail := self._past(path.stem)):
                    past.append({k: detail.get(k) for k in self._BRIEF})
        return {"rev": self.rev, "runs": [*past, *(self._brief(r) for r in self.runs.values())]}

    async def rpc_run(self, payload: dict) -> dict:
        run_id = str(payload.get("run") or "")
        run = self.runs.get(run_id)
        detail = self._detail(run) if run is not None else self._past(run_id)
        if detail is None:
            return {"error": "unknown_run"}
        history = [h for h in self._history(run_id) if h.get("type") != "state"]
        return _fit_run(detail, history)

    _BRIEF = ("run", "flow", "stage", "status", "turn", "met", "total")

    def _detail(self, run: F.Run) -> dict:
        return {
            **self._brief(run),
            "reason": run.reason,
            "feedback": run.feedback,
            "max_turns": run.flow.max_turns,
            "inputs": run.inputs,
            "cwd": run.cwd,
            "session": run.session,
            "trail": run.trail,
            "added": run.added,
            "decisions": run.decisions,
            "asker": run.asker,
            "stages": {
                sid: {
                    "turns": st.turns,
                    "output": st.output[-F.OUTPUT_LIMIT :],
                    "criteria": [
                        {"text": c.text, "met": c.met, "reason": c.reason} for c in st.criteria
                    ],
                    "output_check": (
                        {"met": st.output_check[0], "reason": st.output_check[1]}
                        if st.output_check
                        else None
                    ),
                }
                for sid, st in run.stages.items()
            },
            # ponytail: the window draws the run over flowGet (the file), not the launched copy
            "checks": self._check_log.get(run.id, []),
        }

    async def rpc_action(self, payload: dict) -> dict:
        """Same effect as the voice tool `flow` (pause, resume, goto, cancel, add, status,
        adopt), with `session` and `fresh` as there."""
        action = str(payload.get("action") or "status")
        if action not in ("status", "add", "pause", "resume", "goto", "cancel", "adopt"):
            return {"error": "unknown_action", "detail": action}
        run = str(payload.get("run") or "") or None
        criterion = payload.get("criterion")
        stage = payload.get("stage")
        session = str(payload.get("session") or "") or None
        fresh = bool(payload.get("fresh"))
        return json.loads(
            await self._tool_flow(action, run, criterion, stage, session, fresh)  # type: ignore[arg-type]
        )


def _by_field(errors: list[str]) -> dict[str, str]:
    """``campo: problema`` lines as a map, for marking errors on the node and field."""
    out: dict[str, str] = {}
    for line in errors:
        key, _, problem = line.partition(": ")
        out[key] = f"{out[key]}; {problem}" if key in out else problem
    return out


def _fit_run(detail: dict, history: list[dict]) -> dict:
    """flowRun within the RPC cap: a run past 15 KiB came back as an error and the window
    showed «Ejecución no disponible». Texts are clipped, then the oldest history lines go
    (counted in `history_omitted`); the whole history stays on disk."""

    def size(d: dict) -> int:
        return len(json.dumps(d, ensure_ascii=False).encode())

    def clipped(d: dict, limit: int) -> dict:
        return {k: F.clip(v, limit) if isinstance(v, str) else v for k, v in d.items()}

    stages = {sid: clipped(st, STAGE_CHARS) for sid, st in detail.get("stages", {}).items()}
    out = {**detail, "stages": stages, "history": [clipped(h, HISTORY_CHARS) for h in history]}
    # ponytail: one dump per dropped line, O(n²) on a few dozen lines
    while out["history"] and size(out) > RPC_LIMIT:
        out["history"].pop(0)
        out["history_omitted"] = out.get("history_omitted", 0) + 1
    return out


def _json_rpc(handler: Callable[[dict], Awaitable[dict]]):
    """LiveKit RPC: JSON payload in, JSON out; errors go back as `{"error": ...}`."""

    async def call(data) -> str:
        try:
            payload = json.loads(getattr(data, "payload", "") or "{}")
        except ValueError:
            payload = {}
        try:
            result = await handler(payload if isinstance(payload, dict) else {})
        except Exception as exc:
            logger.exception("flow rpc failed")
            result = {"error": "internal", "detail": str(exc)}
        text = json.dumps(result, ensure_ascii=False)
        if len(text.encode()) <= RPC_LIMIT:
            return text
        # Past LiveKit's 15 KiB cap (flowGet of a long FLOW.md): gzip + base64, the window
        # unpacks `{"gz": ...}` (useLiveKit notifyAgent).
        # ponytail: a reply past the cap even gzipped (~5x) still fails; chunk tickets then
        packed = base64.b64encode(gzip.compress(text.encode())).decode("ascii")
        return json.dumps({"gz": packed})

    return call
