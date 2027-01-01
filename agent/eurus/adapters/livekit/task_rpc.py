"""The task engine: joins the cards (adapters/task_file.py), the ACP host's sessions, the flows
and the voice queue. It serves the `task` and `code_start` tools and the `taskList`, `taskGet`
and `taskAction` RPC, and publishes the `eurus.tasks` attribute. Contract: docs/tasks.md."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import shlex
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from livekit.agents import ChatContext, function_tool
from loguru import logger

from eurus.adapters.livekit import judging
from eurus.adapters.livekit.factory import build_llm
from eurus.adapters.livekit.llm_text import complete as llm_complete
from eurus.adapters.livekit.proactive import TextSource
from eurus.adapters.task_file import GENERAL, PROGRESS, TaskError, TaskFiles
from eurus.agent.tool_search import live_list, user_spoke, without_empty
from eurus.application import flows as F
from eurus.application import questions as Q
from eurus.application import tasks as T
from eurus.application.capability_index import alike
from eurus.application.files import locked, write_atomic
from eurus.application.mailbox import Drop, Entry, Keep
from eurus.code_agents import ops
from eurus.code_agents.host import confine
from eurus.tools.projects_tool import iter_cards

RESUME = "resumen.md"
CONTEXT = "contexto.md"
CONTEXT_CAP = 8000  # a longer context goes to its session as a path
PROGRESS_CAP = 600
STATE = "estado.json"
TICK = 2.0  # hand edits of a card reach the clients within this
DUE_EVERY = 30.0
STARTING_TTL = 120.0  # a claimed turn that never started stops counting
REJECTIONS = 3
CHECK_TIMEOUT = 300
_REVIEWING: set[str] = set()  # turns of code this process is checking now
MOVE_TIMEOUT = 900  # compacting a long conversation takes minutes
LEVELS = ("light", "medium", "high")
SECTIONS = ("Objetivo", "Terminado cuando", "Ya decidido", "Siguiente paso")
RESUME_TEMPLATE = "# {title}\n" + "".join(f"\n## {s}\n" for s in SECTIONS)

TASK_INSTRUCTIONS = """Eres la sesión de la tarea «{title}» (tipo: {type}, ref: {ref}).
Investigas, planeas y escribes documentos y specs. NO escribes código del proyecto: el sistema lo impide. Solo puedes escribir en:
{writable}
Etapas: Análisis, Revisión, Código y Cierre; salta las que no hagan falta.
- Antes de una investigación larga o un flujo, mira lo necesario, muestra una tarjeta `plan` con los pasos y detente. Una consulta simple se responde sin tarjeta.
- Documentos en {folder}: `resumen.md` y `plan.md` siempre, antes de pedir la aprobación, y `contexto.md` con lo que haga falta para seguir sin esta conversación (si haces un cambio de OpenSpec, créalo en openspec/changes, enlázalo en resumen.md y no lo repitas en plan.md).
- `resumen.md` lleva Objetivo, Terminado cuando, Ya decidido y Siguiente paso en unas diez líneas. Reescríbelo en cada decisión y al cerrar cada etapa, sin historial.
- Se aprueba una sola vez, con una tarjeta `review` cuando los documentos están escritos y no queda ninguna decisión pendiente. Lleva todo lo que el usuario aprueba:
  - `"criteria": [{{"text", "command"}} o {{"text", "by_user": true}}]`: `text` en lenguaje claro, `command` de una sola línea que termina con error si no se cumple, y `by_user` para lo que comprueba el usuario. Ponlos todos cada vez que la muestres.
  - `"handoff": {{"order", "objective", "files", "decisions", "validation", "context_file"}}` y `cwd`, la ruta absoluta de la carpeta donde se trabaja. No añade nada que no esté en los documentos: lo que falte se escribe antes en plan.md.
  - `level` (light, medium, high), la dificultad estimada del código.
  - `model` y `model_reason`: el modelo que propones para el código, de los que ofrece este agente, y por qué en una frase, según el trabajo que describe el plan.{models}
  - `flow`, solo si el usuario pidió uno.
- Eurus pone sus opciones: aprobar y empezar, aprobar y dejar para después, o cambiar algo. Al aprobar, escribe {folder}/checklist.md (no lo edites) y esta misma sesión pasa al código con el encargo: no pidas otro permiso.
- Si no hay código que escribir, la tarjeta `review` (archivos) o `analysis` (informe) va sin `handoff`.
- Al terminar una etapa, acaba con la línea «Estado: listo»: Eurus comprueba entonces el checklist y te devuelve lo que no pase.
"""  # noqa: E501

MODEL_ARGS = {
    "model": {
        "type": "string",
        "description": "The model the user confirmed or named: an id of `models`.",
    },
    "proposed_model": {"type": "string", "description": "The one you proposed, if you did."},
    "model_reason": {"type": "string", "description": "Why you proposed it, in one sentence."},
    "profile": {
        "type": "string",
        "description": "Agent profile, only when its session is not open yet. Omit for the "
        "default.",
    },
}

TASK_TOOL = {
    "name": "task",
    "description": (
        "The user's tasks (lines of the project cards). list (query, project, done; every task, or "
        "those of that project), show (ref), add "
        "(title, project, type, due; start=true when it needs analysis, which opens its own "
        "session without asking; new=true only after similar_task, for another one), "
        "update (ref, title, type, due), complete (only on the user's yes; "
        "stop=true when a session works on it), discard (same rules: close it without doing it, "
        "for old or dropped tasks), reopen, start (open or return its "
        "only session; needs_model=true with `models`: it is open and waits, so propose one with "
        "its reason and call start again with the `model` the user wants; if they already named "
        "one, give it from the first call), check (run its checklist), link (ref, session), "
        "check_point (ref, index), "
        "review_part (ref, file, part, verdict ok|change|explain, text), approve_rest (the "
        "user says the rest is fine; start=true only if they also said to go on with the code), "
        "program (start the code left for later). ref is "
        "'<project>/<id>', an id or words of the title. Errors: unknown_task, ambiguous (ask "
        "which), similar_task (add: `matches` are open ones that look the same), "
        "asked=true (a card asks the user: not done yet), "
        "needs_confirmation (ask them), already_done, "
        "model_unavailable (say so and offer `models`), documents_missing (its session has not "
        "written them yet), waiting_answer (its question is answered first), "
        "busy (ask whether to stop it), unknown_part, stale_review, "
        "unknown_project (projects has the names), invalid_value."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["list", "show", "add", "update", "complete", "discard", "reopen", "start",
                         "check", "link", "check_point", "review_part", "approve_rest", "program"],
            },
            "ref": {"type": "string"},
            "session": {"type": "string", "description": "Agent session id, for link."},
            "query": {"type": "string"},
            "done": {"type": "boolean"},
            "title": {"type": "string"},
            "detail": {
                "type": "string",
                "description": "Context to pick the task up later without the conversation: what "
                "is wanted, why, what is known and decided. Required on add, unless the user "
                "is just jotting something down: their own words are kept.",
            },
            "files": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Paths of the files that give it context (add, update).",
            },
            "project": {
                "type": "string",
                "description": "add: omit for the active card; 'general' only if unrelated to it. "
                "list: omit for all.",
            },
            "type": {"type": "string", "description": "investigar, analizar, planear, hacer…"},
            "due": {"type": "string", "description": "AAAA-MM-DD or AAAA-MM-DD HH:MM, local."},
            "level": {
                "type": "string",
                "enum": ["light", "medium", "high"],
                "description": "Estimated difficulty, kept as data.",
            },
            **MODEL_ARGS,
            "start": {"type": "boolean"},
            "new": {"type": "boolean"},
            "stop": {"type": "boolean"},
            "index": {"type": "integer"},
            "file": {"type": "string"},
            "part": {"type": "string"},
            "verdict": {"type": "string", "enum": ["ok", "change", "explain"]},
            "text": {"type": "string"},
        },
        "required": ["action"],
        "additionalProperties": False,
    },
}  # fmt: skip

MODEL_PROMPT = """You propose which model a coding agent should use to analyse and plan a task.
Weigh the task itself, its context and the models offered now. An analysis usually deserves one of
the most capable; a trivial one does not. Answer only JSON: {"model": "<id from the list>",
"reason": "<one short sentence in Spanish, for the user>"}"""

CODE_TOOL = {
    "name": "code_start",
    "description": (
        "Start code with a handoff. With task (its ref), the session of that task goes on from "
        "its analysis to the code: starting=true, and its result arrives as a notice; with its "
        "plan approved and unchanged nobody is asked again. Without task, a small change opens "
        "one session of its own. Requires order (what the user asked), objective and "
        "validation; files, decisions and at most one context_file. user_ordered=true only when "
        "the user just ordered this code in this turn; otherwise they are asked first. flow, "
        "only when the user asks for one: 'software-factory' runs from its build stage. "
        "Errors: invalid_handoff (missing), analysis_not_approved, criteria_not_agreed (the task "
        "session must agree the acceptance criteria first), needs_model (propose one of "
        "`models` with its reason and call again with `model`), model_unavailable (say so and "
        "offer `models`), waiting_answer (its open question first), needs_confirmation (ask the "
        "user and call again with user_ordered), not_ordered, busy, other_agent (its session is "
        "of another profile)."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "order": {"type": "string"},
            "objective": {"type": "string"},
            "files": {"type": "array", "items": {"type": "string"}},
            "decisions": {"type": "array", "items": {"type": "string"}},
            "validation": {"type": "string"},
            "context_file": {"type": "string"},
            "task": {"type": "string"},
            "cwd": {"type": "string", "description": "Project folder, when there is no task."},
            "level": {"type": "string", "enum": ["light", "medium", "high"]},
            **MODEL_ARGS,
            "flow": {"type": "string"},
            "user_ordered": {"type": "boolean"},
        },
        "required": ["order", "objective", "validation"],
        "additionalProperties": False,
    },
}


def users_turn(items) -> bool:
    """The last message that is not Eurus' own is the user's: what Eurus says before calling a
    tool («La marco») does not take the turn from them."""
    said = [i for i in items if i.type == "message" and i.role != "assistant"]
    return bool(said) and said[-1].role == "user"


def users_words(items) -> str:
    said = next((i for i in reversed(items) if user_spoke(i)), None)
    return (said.text_content or "").strip() if said else ""


class TaskNotices(TextSource):
    """The tasks' notices in the voice queue: said only while they still hold."""

    def __init__(self, runtime, engine: TaskEngine) -> None:
        super().__init__(runtime)
        self.engine = engine

    async def check(self, entry: Entry):
        return Keep() if await self.engine.current(entry) else Drop()

    def body(self, entry: Entry) -> str:
        if entry.kind == "task_due" and entry.stage != "stale":  # without the ones closed since
            return self.engine.due_text(entry.data["refs"])
        return super().body(entry)


class TaskEngine:
    def __init__(
        self,
        projects_dir: Path,
        core,
        *,
        options: dict,
        queue=None,
        publish: Callable | None = None,
        user_ordering: Callable[[], bool] = lambda: False,
        users_words: Callable[[], str] = lambda: "",
        flows=None,
        llm_for=build_llm,
        complete=llm_complete,
        voice_llm=None,
        connected: Callable[[], bool] = lambda: True,
        ask_user: Callable | None = None,  # (question, options) → chosen id, or None
        active_card: Callable[[], str | None] = lambda: None,
    ) -> None:
        self.files, self.core, self.options = TaskFiles(projects_dir), core, options
        self.queue, self._publish, self.flows = queue, publish, flows
        self.user_ordering, self.connected = user_ordering, connected
        self.users_words = users_words
        self._llm_for, self._complete, self._voice_llm = llm_for, complete, voice_llm
        self.ask_user, self.active_card = ask_user, active_card
        self.rev = 0
        self.asked: dict[str, dict] = {}  # question id → question, of task sessions
        self._stamp: tuple = ()
        self._moving: set[str] = set()  # refs whose code is starting now
        self._closing: set[str] = set()  # refs with a complete/discard card open
        self._checking: dict[str, asyncio.Lock] = {}  # one run of checks at a time per task
        self._jobs: set[asyncio.Task] = set()
        self._ticker: asyncio.Task | None = None
        self.tools = [
            function_tool(self._task_tool, raw_schema=TASK_TOOL),
            function_tool(self._code_tool, raw_schema=CODE_TOOL),
        ]

    # ── Wiring ──────────────────────────────────────────────────────────────

    def register(self, participant=None) -> None:
        self.core.listeners.append(self.on_event)
        if participant is not None:
            for name, handler in (
                ("taskList", self.rpc_list),
                ("taskGet", self.rpc_get),
                ("taskAction", self.rpc_action),
            ):
                participant.register_rpc_method(name, _json_rpc(handler))
        self._ticker = asyncio.create_task(self._tick())
        self._spawn(self._resume_results())
        self._spawn(self._recall_questions())

    async def _recall_questions(self) -> None:
        """The cards that were already open when this engine started."""
        for session in await self._sessions():
            if question := session.get("question"):
                await self._asked(question)

    def close(self) -> None:
        if self._ticker is not None:
            self._ticker.cancel()
        with contextlib.suppress(ValueError):
            self.core.listeners.remove(self.on_event)

    def _spawn(self, coro) -> None:
        job = asyncio.create_task(coro)
        self._jobs.add(job)
        job.add_done_callback(self._jobs.discard)

    async def idle(self) -> None:
        """Waits for the work events started (tests)."""
        while self._jobs:
            await asyncio.gather(*list(self._jobs), return_exceptions=True)
            await asyncio.sleep(0)  # gather of finished jobs does not yield to discard them

    async def changed(self) -> None:
        self.rev += 1
        if self._publish is None:
            return
        try:
            sessions = await self._sessions()
            waiting = sum(1 for s in sessions if s.get("kind") == "task" and s.get("question"))
            value = json.dumps({"rev": self.rev, "waiting": waiting})
            await self._publish({"eurus.tasks": value})
        except Exception as exc:
            logger.debug("eurus.tasks attribute failed | {}", exc)

    async def _tick(self) -> None:
        due_at = 0.0
        while True:
            try:
                if self.connected():
                    stamp = self._stamps()
                    if stamp != self._stamp:
                        first, self._stamp = not self._stamp, stamp
                        if not first:
                            await self.changed()
                    if time.monotonic() >= due_at:
                        due_at = time.monotonic() + DUE_EVERY
                        await self.announce_due(datetime.now())
                        await self.pump()
            except Exception:
                logger.exception("task tick failed")
            await asyncio.sleep(TICK)

    def _stamps(self) -> tuple:
        paths = [p for name in self.files.projects()
                 for p in (self.files.card(name), self.files.done_file(name))]  # fmt: skip
        return tuple((str(p), p.stat().st_mtime_ns) for p in paths if p.exists())

    # ── Reading ─────────────────────────────────────────────────────────────

    async def _sessions(self) -> list[dict]:
        try:
            return (await self.core.call("list")).get("sessions") or []
        except Exception as exc:
            logger.warning("task sessions not listed | {}", exc)
            return []

    def _all(self, done: bool = False) -> list[tuple[str, T.Task]]:
        out = []
        for project in self.files.projects():
            open_, finished = self.files.read(project)
            out += [(project, t) for t in (finished if done else open_)]
        return out

    def live(self, sessions: list[dict]) -> list[str]:
        """The open tasks for the live state, one short line each: ref, stage, due. The ref
        already reads as the title (its id is the title's slug) and is what `task` takes.
        `sessions` as the core last listed them (no call: this is read on every `state`)."""
        # ponytail: every open task; cap or group by project if a user keeps hundreds open.
        out = []
        for project, task in self._all():
            b = self.brief(project, task, sessions)
            notes = [b["stage"], f"due {b['due']}" if b["due"] else None]
            notes += ["overdue"] if b["overdue"] else []
            notes += ["waits for the user's answer"] if b["waiting"] else []
            out.append(" · ".join([b["ref"], *filter(None, notes)]))
        return out

    def resolve(self, ref: str, done: bool = False) -> tuple[str, T.Task]:
        """By `<project>/<id>`, id or words of the title."""
        ref = (ref or "").strip()
        found = self._all(done)
        hits = [x for x in found if f"{x[0]}/{x[1].id}" == ref or x[1].id == ref]
        if not hits and ref:
            words = ref.casefold().split()
            hits = [x for x in found if all(w in x[1].text.casefold() for w in words)]
        if len(hits) == 1:
            return hits[0]
        if hits:
            raise TaskError("ambiguous", [f"{p}/{t.id}: {t.title}" for p, t in hits])
        if not done:
            try:
                self.resolve(ref, done=True)
            except TaskError:
                pass
            else:
                raise TaskError("already_done")
        raise TaskError("unknown_task")

    def state(self, project: str, task_id: str) -> dict:
        try:
            data = json.loads((self.files.folder(project, task_id) / STATE).read_text())
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    @contextlib.contextmanager
    def editing(self, project: str, task_id: str):
        """The task's state file, which only Eurus writes, changed under a lock."""
        with self.files.locked(project):
            state = self.state(project, task_id)
            before = json.dumps(state, sort_keys=True)
            yield state
            if json.dumps(state, sort_keys=True) != before:
                path = self.files.folder(project, task_id) / STATE
                write_atomic(path, json.dumps(state, indent=2, ensure_ascii=False))

    def documents(self, project: str, task_id: str) -> list[Path]:
        folder = self.files.folder(project, task_id)
        return sorted(folder.glob("*.md")) if folder.is_dir() else []

    def change_dir(self, project: str, task_id: str) -> Path | None:
        """The OpenSpec change the summary links."""
        text = _read(self.files.folder(project, task_id) / RESUME)
        found = re.search(r"([^\s()\[\]<>`]*openspec/changes/[\w.-]+)", text)
        if not found:
            return None
        path = Path(found[1]).expanduser()
        if not path.is_absolute():
            root = self._openspec_root(project)
            path = root.parent.parent / path if root else path
        return path if path.is_dir() else None

    def review_parts(self, project: str, task_id: str) -> dict[str, dict]:
        """What needs the user's review: plans, comparisons and the specs of its change."""
        out = {}
        for path in self.documents(project, task_id):
            if path.name.startswith(("plan", "comparacion", "comparación")):
                out[str(path)] = T.parts(_read(path))
        if change := self.change_dir(project, task_id):
            for path in sorted(change.rglob("*.md")):
                out[str(path)] = T.parts(
                    _read(path), *(T.REQUIREMENTS if path.name == "spec.md" else ())
                )
        return out

    def approved(self, project: str, task_id: str) -> bool:
        state = self.state(project, task_id)
        documents = self.review_parts(project, task_id)
        if documents:
            return not T.pending_parts(documents, state.get("accepted") or {})
        return state.get("analysis_ok") is True

    def missing_documents(self, project: str, task_id: str) -> list[str]:
        """What an analysis must have written in its folder before it can be approved."""
        folder = self.files.folder(project, task_id)
        missing = [] if T.written(_read(folder / RESUME)) else [RESUME]
        planned = any(
            path.name.startswith("plan") and T.written(_read(path))
            for path in self.documents(project, task_id)
        )
        if not planned and not self.change_dir(project, task_id):
            missing.append("plan.md")
        return missing

    def points(self, project: str, task_id: str) -> list[dict]:
        return T.checklist(_read(self.files.folder(project, task_id) / T.CHECKLIST))

    def agreed(self, project: str, task: T.Task) -> bool:
        """The user accepted its criteria. Tasks to just do need none; those of before
        `criteria` accepted the commands of their plan card."""
        state = self.state(project, task.id)
        return task.meta.get("tipo") == "hacer" or bool(
            state.get("agreed") or state.get("commands")
        )

    def brief(self, project: str, task: T.Task, sessions: list[dict], done=False) -> dict:
        ref = f"{project}/{task.id}"
        session = next((s for s in sessions if s.get("session") == task.meta.get("sesion")), None)
        own = task.meta.get("sesion")
        code = [s for s in sessions if s.get("kind") == "code" and s.get("task") == ref]
        state = self.state(project, task.id)
        question = (session or {}).get("question")
        kind = (question or {}).get("card", {}).get("kind")
        stage = None
        if (session or code or state.get("approved_at")) and not done:
            stage = T.stage(
                coding=ref in self._moving or any(s.get("busy") for s in code),
                approved=self.approved(project, task.id),
                proposal=bool(state.get("proposal") or state.get("deferred")),
                question=kind,
            )
        due = T.due(task.meta.get("para"))
        linked = {x["id"] for x in state.get("sessions") or []}
        out = {
            "ref": ref, "title": task.title, "type": task.meta.get("tipo", ""), "project": project,
            "due": task.meta.get("para") if due else None,
            "overdue": bool(due and not done and due <= datetime.now()),
            "stage": stage, "waiting": question, "session": own,
            "runs": state.get("runs") or [],
            "codeSessions": [
                sid for sid in dict.fromkeys(
                    [s.get("session") for s in code]
                    + [s.get("session") for s in sessions if s.get("session") in linked]
                ) if sid != own
            ],
        }  # fmt: skip
        if points := self.points(project, task.id):
            validated = sum(p["done"] for p in points)
            out["criteria"] = {"validated": validated, "total": len(points)}
        if ref in self._moving or (session and session.get("busy")):
            out["busy"] = True
        if session and state.get("choose"):
            out |= {"needsModel": True, **state["choose"]}
        if state.get("queued_at"):
            out["queued"] = True
        if task.meta.get("para") and not due:
            out["warning"] = "fecha ilegible"
        if done:
            key = "discarded" if "descartada" in task.meta else "done"
            out[key] = task.meta.get("descartada") or task.meta.get("hecha")
        return out

    async def rpc_list(self, payload: dict) -> dict:
        done = payload.get("done") is True
        query = str(payload.get("query") or "").casefold().split()
        sessions = await self._sessions()
        tasks = [
            self.brief(p, t, sessions, done) for p, t in self._all(done)
            if all(w in f"{p} {t.text}".casefold() for w in query)
        ]  # fmt: skip
        return {"tasks": tasks, "projects": self.files.projects(), "active": self.active_card()}

    async def rpc_get(self, payload: dict) -> dict:
        ref = str(payload.get("ref") or "")
        try:
            project, task = self.resolve(ref)
            done = False
        except TaskError as exc:
            if exc.code != "already_done":
                return _error(exc)
            project, task = self.resolve(ref, done=True)
            done = True
        folder = self.files.folder(project, task.id)
        state = self.state(project, task.id)
        documents = self.review_parts(project, task.id)
        pending = T.pending_parts(documents, state.get("accepted") or {})
        review = [
            {"file": name, "part": title, "digest": T.digest(body),
             "accepted": (name, title) not in pending}
            for name, found in documents.items() for title, body in found.items()
        ]  # fmt: skip
        change = self.change_dir(project, task.id)
        return {
            **self.brief(project, task, await self._sessions(), done),
            "summary": _read(folder / RESUME),
            "checklist": [
                {k: v for k, v in p.items() if k != "line"} for p in self.points(project, task.id)
            ],
            "documents": [str(p) for p in self.documents(project, task.id)],
            "change": str(change) if change else None,
            "review": review,
            "deferred": state.get("deferred"),
            "stages": state.get("stages") or {},
            **(await self._code_models(state, task) if state.get("deferred") else {}),
            "files": state.get("files") or [],
            "detail": _read(folder / CONTEXT),
            "contextFiles": state.get("context_files") or [],
            "history": state.get("sessions") or [],
        }

    # ── Actions ─────────────────────────────────────────────────────────────

    async def rpc_action(self, payload: dict) -> dict:
        return await self.act(payload, by_user=True)

    async def act(self, p: dict, by_user: bool) -> dict:
        action = str(p.get("action") or "")
        handler = getattr(self, f"_do_{action}", None)
        if handler is None:
            return {"ok": False, "code": "invalid_value"}
        try:
            out = await handler(p, by_user)
        except TaskError as exc:
            return _error(exc)
        except confine.ConfineError as exc:
            return {"ok": False, "code": "task_confine_unavailable", "detail": str(exc)}
        except Exception as exc:
            logger.exception("task action failed | {}", action)
            return {"ok": False, "code": "failed", "detail": str(exc)}
        if out.get("ok"):
            await self.changed()
        return out

    async def _result(self, project: str, task: T.Task, **extra) -> dict:
        closed = task.done or "descartada" in task.meta
        brief = self.brief(project, task, await self._sessions(), done=closed)
        return {"ok": True, "task": brief, **extra}

    async def _do_add(self, p: dict, by_user: bool) -> dict:
        project = str(p.get("project") or GENERAL)
        if p.get("due") and not T.due(p["due"]):
            raise TaskError("invalid_value")
        meta = {"tipo": p.get("type"), "para": p.get("due")}
        task = self.files.add(project, str(p.get("title") or ""), **meta)
        self._set_context(project, task.id, p)
        if p.get("start"):
            return await self._do_start({**p, "ref": f"{project}/{task.id}"}, by_user)
        return await self._result(project, task)

    async def _do_link(self, p: dict, by_user: bool) -> dict:
        project, task = self.resolve(p.get("ref"))
        sid = p.get("session")
        session = next((s for s in await self._sessions() if s.get("session") == sid), None)
        if session is None:
            raise TaskError("invalid_value")
        self.link(project, task.id, session)
        return await self._result(project, task)

    async def _do_update(self, p: dict, by_user: bool) -> dict:
        project, task = self.resolve(p.get("ref"))
        if p.get("due") and not T.due(p["due"]):
            raise TaskError("invalid_value")
        task = self.files.update(
            project, task.id, title=p.get("title"), tipo=p.get("type"), para=p.get("due")
        )
        self._set_context(project, task.id, p)
        return await self._result(project, task)

    def _set_context(self, project: str, task_id: str, p: dict) -> None:
        if isinstance(detail := p.get("detail"), str):
            folder = self.files.folder(project, task_id)
            folder.mkdir(parents=True, exist_ok=True)
            (folder / CONTEXT).write_text(detail.strip(), encoding="utf-8")
        if paths := [str(Path(f).expanduser()) for f in p.get("files") or [] if f]:
            with self.editing(project, task_id) as state:
                state["context_files"] = list(
                    dict.fromkeys([*(state.get("context_files") or []), *paths])
                )

    def context_paths(self, project: str, task_id: str) -> list[str]:
        own = self.files.folder(project, task_id) / CONTEXT
        listed = self.state(project, task_id).get("context_files") or []
        return ([str(own)] if _read(own) else []) + listed

    def _sessions_of(self, project: str, task: T.Task, sessions: list[dict]) -> list[dict]:
        ref = f"{project}/{task.id}"
        ids = {x["id"] for x in self.state(project, task.id).get("sessions") or []}
        ids.add(task.meta.get("sesion"))
        ids |= self._run_sessions(project, task.id)
        return [
            s for s in sessions
            if not s.get("default") and (s.get("session") in ids or s.get("task") == ref)
        ]  # fmt: skip

    async def _do_discard(self, p: dict, by_user: bool) -> dict:
        return await self._do_complete(p, by_user, discard=True)

    async def _do_complete(self, p: dict, by_user: bool, discard: bool = False) -> dict:
        project, task = self.resolve(p.get("ref"))
        if not by_user and self.ask_user is None:
            raise TaskError("needs_confirmation")
        ref = f"{project}/{task.id}"
        sessions = await self._sessions()
        owned = self._sessions_of(project, task, sessions)
        working = [s["session"] for s in owned if s.get("busy")]
        if not by_user:  # not the user's turn: they decide on a card, without holding the reply
            if ref not in self._closing:
                self._closing.add(ref)
                self._spawn(self._ask_close(ref, task.title, discard, bool(working)))
            return {"ok": True, "asked": True}
        if working:
            if not p.get("stop"):
                raise TaskError("busy")
            for sid in working:
                await self.core.call("cancel", id=sid)
        with self.editing(project, task.id) as state:
            for key in ("queued_at", "proposal", "deferred"):
                state.pop(key, None)
        for run in self._runs_of(project, task.id):
            if run.status in ("running", "paused"):
                with contextlib.suppress(Exception):
                    await self.flows.cancel(run.id)
        for session in owned:
            self.link(project, task.id, session)
        task = self.files.complete(project, task.id, discard=discard)
        for session in owned:
            await self.core.call("end", id=session["session"])
        return await self._result(project, task)

    async def _ask_close(self, ref: str, title: str, discard: bool, working: bool) -> None:
        verb = "Descartar" if discard else "Completar"
        detail = f"Proyecto {ref.split('/')[0]}."
        if working:
            detail += " Su sesión está trabajando: se detendrá."
        options = [{"id": "accept", "label": "Aceptar"}, {"id": "reject", "label": "Rechazar"}]
        try:
            if await self.ask_user(f"{verb} «{title}»\n{detail}", options) == "accept":
                action = "discard" if discard else "complete"
                await self.act({"action": action, "ref": ref, "stop": working}, by_user=True)
        except Exception as exc:
            logger.warning("task card not answered | {}", exc)
        finally:
            self._closing.discard(ref)

    async def _do_reopen(self, p: dict, by_user: bool) -> dict:
        project, task = self.resolve(p.get("ref"), done=True)
        return await self._result(project, self.files.reopen(project, task.id))

    def _own(self, project: str, task: T.Task, sessions: list[dict]) -> dict | None:
        """The live session of a task: the one opened for it or, without one, the last linked to
        it that is not a flow's nor another task's. There is only one."""
        live = {s["session"]: s for s in sessions}
        if found := live.get(task.meta.get("sesion")):
            return found
        taken = {t.meta.get("sesion") for _, t in self._all()} | self._run_sessions(
            project, task.id
        )
        entries = self.state(project, task.id).get("sessions") or []
        mine = next(
            (live[e["id"]] for e in reversed(entries)
             if e["id"] in live and e["id"] not in taken and not live[e["id"]].get("default")),
            None,
        )  # fmt: skip
        if mine:
            self.files.update(project, task.id, sesion=mine["session"])
        return mine

    async def _do_start(self, p: dict, by_user: bool) -> dict:
        project, task = self.resolve(p.get("ref"))
        wanted = {k: p[k] for k in MODEL_ARGS if p.get(k)}
        own = self._own(project, task, await self._sessions())
        if own:
            sid, choose = own["session"], self.state(project, task.id).get("choose")
            if choose and (wanted.get("model") or len(choose["models"]) < 2):
                await self._send_off(project, task, sid, wanted)
                choose = None
            elif wanted.get("model"):
                await self._put_model(sid, await self._offer(sid), wanted["model"])
            return await self._started(project, task, sid, choose, existed=True)
        with self.editing(project, task.id) as state:
            state["queued_at"] = state.get("queued_at") or time.time()
            state["wanted"] = wanted
            if p.get("note"):
                state["note"] = p["note"]
            self._note_stage(state, "analysis", level=p.get("level"))
        warnings = await self.pump(f"{project}/{task.id}")
        task = next(t for t in self.files.read(project)[0] if t.id == task.id)
        state = self.state(project, task.id)
        if error := state.get("start_error"):
            with self.editing(project, task.id) as saved:
                saved.pop("start_error", None)
            return {"ok": False, "code": error}
        return await self._started(
            project, task, task.meta.get("sesion"), state.get("choose"),
            queued="queued_at" in state, warnings=warnings,
        )  # fmt: skip

    async def _started(self, project, task, sid, choose, **extra) -> dict:
        waits = {"needs_model": True, **choose} if choose else {}
        return await self._result(project, task, session=sid, **waits, **extra)

    async def _send_off(self, project: str, task: T.Task, sid: str, wanted: dict) -> None:
        """The session is open and nobody has spoken to it: its model goes on and it gets its
        first message. A model its agent does not offer leaves it waiting."""
        with self.editing(project, task.id) as state:  # two answers send one message
            choose = state.pop("choose", None)
            note = state.pop("note", "")
        if choose is None:
            return
        try:
            await self._put_model(sid, choose, wanted.get("model"))
            again, places = choose.get("again"), self.places(project, task.id)
            sent = await self.core.call(
                "prompt", id=sid, turnId=f"turn-task-{int(time.time() * 1000)}",
                content=self._first_message(project, task, places, choose["models"], again)
                + (f"\nEncargo del usuario:\n{note}" if note else ""),
            )  # fmt: skip
            if sent.get("error"):
                raise RuntimeError(sent["error"])
        except Exception:
            with self.editing(project, task.id) as state:
                state["choose"] = choose
                if note:
                    state["note"] = note
            raise
        self._chose(project, task.id, "analysis", choose, wanted)

    async def _put_model(self, sid: str, offer: dict, wanted: str | None) -> None:
        if not wanted:
            return
        chosen = Q.match_model(offer["models"], wanted)
        if chosen is None:
            raise TaskError("model_unavailable", offer["models"])
        if chosen != offer.get("current"):
            out = await self.core.call("set_option", id=sid, configId="model", value=chosen)
            if out.get("error"):
                logger.warning("model not set | {} | {}", chosen, out["error"])
                raise TaskError("model_unavailable", offer["models"])

    async def _offer(self, sid: str) -> dict:
        """The models the agent of a session offers at this moment, and the one in use."""
        try:
            found = (await self.core.call("options", id=sid)).get("options")
        except Exception as exc:
            logger.warning("models not read | {} | {}", sid, exc)
            found = None
        models, current = ops.models_in(found)
        return {"models": models, "current": current}

    async def _code_models(self, state: dict, task: T.Task) -> dict:
        """For the button that starts the code left for later."""
        proposal = state["deferred"]
        offer = await self._offer(task.meta.get("sesion") or "")
        chosen = Q.match_model(offer["models"], proposal.get("model"))
        return {"codeModels": offer["models"], "codeModel": chosen or offer["current"],
                "codeModelReason": proposal.get("model_reason") if chosen else None}  # fmt: skip

    @staticmethod
    def _note_stage(state: dict, stage: str, **fields) -> dict:
        """One entry per stage: what was estimated, proposed, chosen, spent and what came out."""
        entry = state.setdefault("stages", {}).setdefault(stage, {})
        entry.update({k: v for k, v in fields.items() if v is not None})
        return entry

    def _chose(self, project: str, task_id: str, stage: str, offer: dict, wanted: dict) -> None:
        """Which model a stage goes with and who chose it."""
        models = offer.get("models") or []
        proposed = Q.match_model(models, wanted.get("proposed_model"))
        model = Q.match_model(models, wanted.get("model"))
        by = None
        if model:
            by = "propuesta aceptada" if model == proposed else "usuario"
        with self.editing(project, task_id) as state:
            self._note_stage(
                state, stage, model=model or offer.get("current"), chosen_by=by or "sin elegir",
                proposed=proposed, reason=wanted.get("model_reason") if proposed else None,
            )  # fmt: skip

    async def _propose_model(self, project: str, task_id: str) -> None:
        """Marks one of the models offered, with its reason: a proposal the user changes at
        will. It comes from the task and the list of the moment, never from a table."""
        state = self.state(project, task_id)
        choose = state.get("choose")
        task = next((t for t in self.files.read(project)[0] if t.id == task_id), None)
        if not choose or task is None or self._complete is None or self._voice_llm is None:
            return
        level = ((state.get("stages") or {}).get("analysis") or {}).get("level")
        listed = "\n".join(f"- {m['id']}: {m['name']}" for m in choose["models"])
        context = _read(self.files.folder(project, task_id) / CONTEXT)[:4000]
        ctx = ChatContext.empty()
        ctx.add_message(role="system", content=MODEL_PROMPT)
        ctx.add_message(
            role="user",
            content=f"Tarea: {task.title}\nTipo: {task.meta.get('tipo') or 'sin tipo'}\n"
            f"Dificultad estimada: {level or 'sin estimar'}\n{context}\n\nModelos:\n{listed}",
        )
        try:
            raw = await self._complete(self._voice_llm(), ctx)
            said = json.loads(raw[raw.index("{") : raw.rindex("}") + 1])
            proposed = Q.match_model(choose["models"], str(said.get("model") or ""))
        except Exception as exc:
            logger.warning("model not proposed | {} | {}", task_id, exc)
            return
        if proposed is None:
            return
        with self.editing(project, task_id) as state:
            if state.get("choose"):
                state["choose"] |= {"proposed": proposed,
                                    "reason": str(said.get("reason") or "")[:300]}  # fmt: skip
        await self.changed()

    async def _do_check_point(self, p: dict, by_user: bool) -> dict:
        project, task = self.resolve(p.get("ref"))
        if not by_user:
            raise TaskError("invalid_value")
        self._mark(project, task.id, p.get("index"), None if p.get("open") else "usuario")
        if all(x["done"] for x in self.points(project, task.id)):
            self._spawn(self._offer_close(project, task.id))
        return await self._result(project, task)

    async def _do_check(self, p: dict, by_user: bool) -> dict:
        project, task = self.resolve(p.get("ref"))
        if p.get("index") is not None:  # the client's checkbox: the user validates that point
            return await self._do_check_point(p, by_user)
        report = await self.check(project, task.id)
        self._spawn(self._offer_close(project, task.id, report, worked=True))
        return await self._result(project, task, checks=report)

    def _mark(self, project: str, task_id: str, index, by: str | None) -> None:
        path = self.files.folder(project, task_id) / T.CHECKLIST
        with self.files.locked(project):
            text = _read(path)
            if type(index) is not int or not 0 <= index < len(T.checklist(text)):
                raise TaskError("invalid_value")
            path.write_text(T.mark_point(text, index, by), encoding="utf-8")

    def _settle(self, project: str, task_id: str, point: dict, by=None, claimed=False) -> bool:
        """Same, for a point read before a wait: found again by what it says, or left alone."""
        path = self.files.folder(project, task_id) / T.CHECKLIST
        same = ("text", "command", "by_user")
        with self.files.locked(project):
            text = _read(path)
            for index, now in enumerate(T.checklist(text)):
                if all(now[k] == point[k] for k in same) and now["validated"] != "usuario":
                    path.write_text(T.mark_point(text, index, by, claimed), encoding="utf-8")
                    return True
        return False

    async def _do_review_part(self, p: dict, by_user: bool) -> dict:
        project, task = self.resolve(p.get("ref"))
        if not by_user:
            raise TaskError("invalid_value")
        documents = self.review_parts(project, task.id)
        wanted = str(p.get("file") or "")
        name = next((n for n in documents if n == wanted or Path(n).name == wanted), None)
        part = str(p.get("part") or "")
        if name is None or part not in documents[name]:
            raise TaskError("unknown_part")
        if p.get("digest") and p["digest"] != T.digest(documents[name][part]):
            raise TaskError("stale_review")
        verdict = p.get("verdict") or "ok"
        if verdict == "ok":
            with self.editing(project, task.id) as state:
                T.accept(state.setdefault("accepted", {}), documents, name, part)
            await self._approve_if_complete(project, task)
        elif verdict in ("change", "explain"):
            if verdict == "change":
                self._corrected(project, task.id, "analysis")
            ask = "Cambia" if verdict == "change" else "Explícame más"
            words = f"{ask} la parte «{part}» de {name}. {p.get('text') or ''}".strip()
            if not await self._answer_session(project, task, words):
                raise TaskError("invalid_value")
        else:
            raise TaskError("invalid_value")
        return await self._result(project, task)

    async def _do_approve_rest(self, p: dict, by_user: bool) -> dict:
        project, task = self.resolve(p.get("ref"))
        if not by_user:
            raise TaskError("invalid_value")
        if self.missing_documents(project, task.id):
            raise TaskError("documents_missing")
        question = await self._review_card(project, task)
        if question and self._changed_since(project, task.id, question["id"]):
            raise TaskError("stale_review")  # what they saw is not what is there now
        self._accept_all(project, task.id)
        await self._approve_if_complete(project, task, start=p.get("start") is True)
        return await self._result(project, task)

    def _accept_all(self, project: str, task_id: str) -> None:
        documents = self.review_parts(project, task_id)
        with self.editing(project, task_id) as state:
            accepted = state.setdefault("accepted", {})
            for name, title in T.pending_parts(documents, accepted):
                T.accept(accepted, documents, name, title)
            state["analysis_ok"] = True
            state["approved_at"] = time.time()
            self._note_stage(state, "analysis", result="aprobado")

    async def _approve_if_complete(self, project, task: T.Task, start: bool = False) -> None:
        """Everything accepted, part by part. That alone does not start the code: it stays for
        later, one button away, unless the user said to go on (`start`)."""
        if not self.approved(project, task.id) or self.missing_documents(project, task.id):
            return
        self._accept_all(project, task.id)
        card = ((await self._review_card(project, task)) or {}).get("card") or {}
        option = "approve" if start or not card.get("handoff") else "later"
        await self._answer_session(project, task, "Todo revisado: apruebo.", option=option)

    async def _review_card(self, project: str, task: T.Task) -> dict | None:
        """The open card that asks to approve the analysis, if its session has one."""
        question = (self._own(project, task, await self._sessions()) or {}).get("question")
        return question if question and question["card"]["kind"] in Q.ANALYSIS else None

    async def _answer_session(self, project, task: T.Task, text: str, option=None) -> bool:
        question = await self._review_card(project, task)
        if question is None:
            return False
        args = {"request": question["id"], "by": "user", "text": text}
        if option:
            args["option"] = option
        return bool((await self.core.call("respond", **args)).get("ok"))

    def _changed_since(self, project: str, task_id: str, question: str) -> bool:
        """The documents are not the ones there were when that card was shown."""
        shown = (self.state(project, task_id).get("shown") or {}).get(question)
        return shown is not None and shown != self._approval_mark(project, task_id)

    def _corrected(self, project: str, task_id: str, stage: str) -> None:
        with self.editing(project, task_id) as state:
            entry = self._note_stage(state, stage)
            entry["corrections"] = entry.get("corrections", 0) + 1

    async def _do_program(self, p: dict, by_user: bool) -> dict:
        project, task = self.resolve(p.get("ref"))
        if not by_user:
            raise TaskError("invalid_value")
        proposal = self.state(project, task.id).get("deferred")
        if not proposal:
            raise TaskError("invalid_value")
        if proposal.get("approved") != self._approval_mark(project, task.id):
            raise TaskError("stale_review")  # the analysis changed since it was proposed
        if model := p.get("model"):  # chosen beside the button
            proposal = {**proposal, "chosen": model}
        if refused := await self._cannot_start(project, task, proposal):
            return refused
        with self.editing(project, task.id) as state:
            state.pop("deferred", None)  # before starting: two clicks start it once
        return {**await self._launch(project, task, proposal), **await self._result(project, task)}

    # ── Task sessions ───────────────────────────────────────────────────────

    def _card_routes(self) -> dict[str, str]:
        return {c.name: str(Path(c.meta["ruta"]).expanduser())
                for c in iter_cards(self.files.root) if c.meta.get("ruta")}  # fmt: skip

    def _openspec_root(self, project: str) -> Path | None:
        route = self._card_routes().get(project)
        if not route:
            return None
        home = Path.home()
        for folder in (Path(route), *Path(route).parents):
            if folder == home:
                break
            if (folder / "openspec").is_dir():
                return folder / "openspec" / "changes"
        return None

    def places(self, project: str, task_id: str) -> dict:
        """`cwd`, `writable` and `protected` of a task session."""
        folder = self.files.folder(project, task_id)
        routes = self._card_routes()
        route = routes.get(project)
        writable = [str(folder)]
        if changes := self._openspec_root(project):
            writable.append(str(changes))
        return {
            "cwd": route or str(folder),
            "writable": writable,
            "protected": [route] if route else list(routes.values()),
        }

    def _first_message(self, project, task: T.Task, places: dict, models=(), again=False) -> str:
        folder = self.files.folder(project, task.id)
        message = TASK_INSTRUCTIONS.format(
            title=task.text,
            type=task.meta.get("tipo") or "sin tipo",
            ref=f"{project}/{task.id}",
            writable="\n".join(f"- {p}" for p in places["writable"]),
            folder=folder,
            models=" Ahora ofrece: " + ", ".join(m["id"] for m in models) + "." if models else "",
        )
        if again:  # a replacement: the summary, never the old conversation
            summary = _read(folder / RESUME)
            message += f"\nContinúas una tarea empezada en otra sesión. Resumen:\n{summary}\n"
        # What the task already knows goes in the message itself, so nothing depends on the agent
        # opening a file; a very long context goes as its path.
        context = _read(folder / CONTEXT).strip()
        inline = len(context) <= CONTEXT_CAP
        if context and inline:
            message += f"\nContexto de la tarea:\n{context}\n"
        # The summary is already above, or still the empty template.
        known = again or _read(folder / RESUME) == RESUME_TEMPLATE.format(title=task.title)
        skip = {CONTEXT, RESUME} if known else {CONTEXT}
        reads = [str(p) for p in self.documents(project, task.id) if p.name not in skip]
        reads += [p for p in self.context_paths(project, task.id)
                  if not inline or p != str(folder / CONTEXT)]  # fmt: skip
        if reads:
            message += "\nArchivos de la tarea (léelos antes de empezar):\n"
            message += "\n".join(f"- {p}" for p in dict.fromkeys(reads))
        return message

    async def pump(self, asking: str | None = None) -> list[str]:
        """Opens the queued task sessions, oldest first, while there is room, with nothing said:
        its agent tells which models it has, the chosen one goes on and then it gets its first
        message. Without one chosen it waits for it, and unless its opener is `asking`, a notice
        has Eurus propose it."""
        warnings: list[str] = []
        while True:
            claimed = await self._claim()
            if claimed is None:
                return warnings
            project, task = claimed
            state = self.state(project, task.id)
            folder = self.files.folder(project, task.id)
            folder.mkdir(parents=True, exist_ok=True)
            if not (folder / RESUME).exists():
                (folder / RESUME).write_text(
                    RESUME_TEMPLATE.format(title=task.title), encoding="utf-8"
                )
            places = self.places(project, task.id)
            ref, wanted = f"{project}/{task.id}", state.get("wanted") or {}
            opened = await ops.open_session(
                self.core, kind="task", task=ref, profile=wanted.get("profile"), **places
            )
            if not opened["success"]:
                logger.warning("task session not opened | {} | {}", task.id, opened["error"])
                known = opened["error"] == "task_confine_unavailable"
                with self.editing(project, task.id) as saved:
                    saved.pop("starting_at", None)
                    saved["start_error"] = opened["error"] if known else "failed"
                continue
            sid = opened["session"]
            with self.editing(project, task.id) as saved:
                saved.pop("starting_at", None)
                saved.pop("wanted", None)
                saved["choose"] = {"models": opened["models"], "current": opened["model"],
                                   "again": bool(task.meta.get("sesion"))}  # fmt: skip
            self.files.update(project, task.id, sesion=sid)
            missing = None
            if wanted.get("model") or len(opened["models"]) < 2:  # nothing to choose
                try:
                    if not opened["models"] and wanted.get("model"):
                        missing, wanted = wanted["model"], {}
                    await self._send_off(project, task, sid, wanted)
                except TaskError:
                    missing = wanted["model"]
                except Exception as exc:
                    logger.warning("task session not started | {} | {}", task.id, exc)
            if missing:
                warnings.append(f"El modelo «{missing}» no está disponible en este agente.")
            if self.state(project, task.id).get("choose"):
                self._spawn(self._propose_model(project, task.id))
                if ref != asking:
                    text = f"{task.title}: su sesión está abierta y espera el modelo. " + (
                        f"{warnings[-1]} " if missing else ""
                    )
                    text += "Propón uno de `models` (`task` start) con su motivo."
                    await self._notify("task_model", task.id, text, ref)
            elif missing and ref != asking:
                await self._notify("task_model", task.id, f"{task.title}: {warnings[-1]}", ref)

    async def _claim(self) -> tuple[str, T.Task] | None:
        sessions = await self._sessions()
        busy = sum(1 for s in sessions if s.get("kind") == "task" and s.get("busy"))
        limit = self.options["max_active"]
        with locked(self.files.root / ".turnos.lock"):  # across calls
            queued, starting = [], 0
            for project, task in self._all():
                state = self.state(project, task.id)
                if time.time() - state.get("starting_at", 0) < STARTING_TTL:
                    starting += 1
                elif state.get("queued_at"):
                    queued.append((state["queued_at"], project, task))
            if not queued or (limit and busy + starting >= limit):
                return None
            _, project, task = min(queued, key=lambda x: x[0])
            with self.editing(project, task.id) as state:
                state.pop("queued_at", None)
                state.pop("start_error", None)
                state.pop("choose", None)
                state["starting_at"] = time.time()
        return project, task

    # ── Coding sessions ─────────────────────────────────────────────────────

    def _approval_mark(self, project: str, task_id: str) -> str:
        documents = self.review_parts(project, task_id)
        return T.digest(json.dumps(documents, sort_keys=True))

    async def open_code(self, handoff: dict, project=None, task=None, extra=None) -> dict:
        """The one way code starts, whoever asks: the card, `code_start` or the button. A task
        goes on in its own session, which the host takes out of its protection; without one, or
        without a task, a session of its own; and a flow, only when asked for, opens the ones
        of its stages."""
        extra = extra or {}
        if missing := T.handoff_problems(handoff):
            return {"ok": False, "code": "invalid_handoff", "missing": missing}
        # The folder the user saw on the card first; a project's card may have no `ruta`.
        cwd = extra.get("cwd") or (self._card_routes().get(project) if project else None)
        if not cwd:
            return {"ok": False, "code": "invalid_handoff", "missing": ["cwd"]}
        flow = extra.get("flow")
        launch = self._flow(flow) if flow else None
        if flow and launch is None:
            return {"ok": False, "code": "invalid_value", "detail": f"unknown flow {flow}"}
        points = self.points(project, task.id) if task else None
        reads = self._handoff_documents(project, task.id) if task else []
        summary = str(self.files.folder(project, task.id) / RESUME) if task else None
        message = T.handoff_message(handoff, points, reads, summary if reads else None)
        wanted = {
            "model": extra.get("chosen") or extra.get("model"),
            "proposed_model": extra.get("model") if extra.get("model_reason") else None,
            "model_reason": extra.get("model_reason"),
        }
        own = self._own(project, task, await self._sessions()) if task and not launch else None
        try:
            if own:
                offer = await self._offer(own["session"])
                out = await self._code_in(own, offer, wanted["model"], message, cwd, extra)
            else:
                out = await self._code_apart(
                    f"{project}/{task.id}" if task else None, cwd, message, wanted, extra, launch,
                    handoff["objective"],
                )  # fmt: skip
                offer = {"models": out.get("models"), "current": out.get("model")}
        except TaskError as exc:
            return _error(exc)
        except Exception as exc:
            logger.warning("code not started | {}", exc)
            known = str(exc) in ("busy", "waiting_answer")
            return {"ok": False, "code": str(exc) if known else "failed", "detail": str(exc)}
        if task is not None:
            if run := out.pop("run", None):
                self.attach_run(project, task.id, run)
            elif not own:
                self.files.update(project, task.id, sesion=out["session"])
            with self.editing(project, task.id) as state:
                for key in ("deferred", "fixes", "choose", "note"):
                    state.pop(key, None)
                self._note_stage(state, "code", level=extra.get("level"))
                if spent := out.get("spent"):  # up to compacting, it was still the analysis
                    T.add_spent(self._note_stage(state, "analysis"), spent)
            if not launch:
                self._chose(project, task.id, "code", offer, wanted)
        keep = ("session", "isolated", "warning", "modelInUse")
        return {"ok": True, **{k: out[k] for k in keep if out.get(k) is not None}}

    def _handoff_documents(self, project: str, task_id: str) -> list[str]:
        """What the code reads on starting: the plan, the context and the specs it approved."""
        own = [str(p) for p in self.documents(project, task_id)
               if p.name not in (T.CHECKLIST, PROGRESS) and T.written(_read(p))]  # fmt: skip
        listed = self.state(project, task_id).get("context_files") or []
        return list(dict.fromkeys([*own, *self.review_parts(project, task_id), *listed]))

    async def _code_in(self, own, offer, model, message, cwd, extra) -> dict:
        """In the task's session: out of its analysis or, if it already writes, as one more
        message. The model is checked before anything moves."""
        sid, turn = own["session"], f"turn-code-{int(time.time() * 1000)}"
        chosen = Q.match_model(offer["models"], model)
        if model and not chosen:
            raise TaskError("model_unavailable", offer["models"])
        if own.get("kind") == "task":
            moved = {k: v for k, v in (("model", chosen), ("request", extra.get("request"))) if v}
            return await self.core.call(
                "to_code", timeout=MOVE_TIMEOUT, id=sid, message=message, turnId=turn, cwd=cwd,
                **moved,
            )  # fmt: skip
        await self._put_model(sid, offer, chosen)
        sent = await self.core.call("prompt", id=sid, content=message, turnId=turn)
        if sent.get("error"):
            raise RuntimeError(sent["error"])
        return {"session": sid}

    async def _code_apart(self, ref, cwd, message, wanted, extra, launch, objective) -> dict:
        first = {} if launch else {"message": message,
                                   "turnId": f"turn-code-{int(time.time() * 1000)}"}  # fmt: skip
        out = await ops.open_session(
            self.core, kind="code", cwd=cwd, isolate=True, task=ref, model=wanted["model"],
            profile=extra.get("profile"), **first,
        )  # fmt: skip
        if not out["success"]:
            raise RuntimeError(out["error"])
        if launch:
            try:
                run = await self.flows.launch(
                    launch, {"objective": objective}, cwd=out.get("cwd") or cwd,
                    stage="build" if "build" in launch.stages else None, note=message,
                    use=out["session"],
                )  # fmt: skip
            except Exception:  # nothing would ever run in it
                with contextlib.suppress(Exception):
                    await self.core.call("end", id=out["session"])
                raise
            out["run"] = run.id
        return out

    def _flow(self, name: str):
        if self.flows is None:
            return None
        found = self.flows.load().get(name)
        return found[0] if found and found[0] and not found[1] else None

    async def code_start(self, p: dict) -> dict:
        handoff = {k: p.get(k) for k in ("order", "objective", "files", "decisions",
                                         "validation", "context_file")}  # fmt: skip
        if missing := T.handoff_problems(handoff):
            return {"ok": False, "code": "invalid_handoff", "missing": missing}
        project = task = None
        if p.get("task"):
            try:
                project, task = self.resolve(p["task"])
            except TaskError as exc:
                return _error(exc)
        extra = {k: p.get(k) for k in ("cwd", "level", "flow", "profile", "model_reason")}
        extra |= {"chosen": p.get("model"), "model": p.get("proposed_model")}
        if p.get("user_ordered") and not self.user_ordering():
            return {"ok": False, "code": "not_ordered"}
        ordered = bool(p.get("user_ordered"))
        if task is None:
            if ordered:
                return await self.open_code(handoff, extra=extra)
        else:
            if refused := await self._cannot_start(project, task, {"handoff": handoff, **extra}):
                return refused
            if not ordered and not self.agreed(project, task):
                return {"ok": False, "code": "criteria_not_agreed"}
            left = self.state(project, task.id).get("deferred") and not self.user_ordering()
            if ordered or (self._settled(project, task, handoff) and not left):
                if not extra["chosen"] and not extra["flow"]:
                    offer = await self._code_offer(project, task)
                    if len(offer["models"]) > 1:
                        return {"ok": False, "code": "needs_model", **offer}
                proposal = self._proposal(project, task.id, handoff, extra)
                return await self._launch(project, task, proposal)
        detail = [handoff["objective"], f"Validación: {handoff['validation']}"]
        detail += [f"Tarea: {task.title} ({project})"] if task else []
        detail += [f"Documento: {handoff['context_file']}"] if handoff.get("context_file") else []
        detail += [f"Flujo: {extra['flow']}"] if extra.get("flow") else []
        model = extra["chosen"] or extra["model"]
        card = {
            "kind": "code", "title": "Escribir el código", "detail": "\n".join(detail),
            "options": [{"id": "accept", "label": "Aceptar"}, {"id": "reject", "label": "Rechazar"},
                        {"id": "later", "label": "Dejar para después"}],
            "handoff": handoff, **{k: extra[k] for k in ("cwd", "level", "flow", "model_reason")
                                   if extra.get(k)}, **({"model": model} if model else {}),
        }  # fmt: skip
        own = self._own(project, task, await self._sessions()) if task else None
        if own:
            try:
                await self.core.call("question", id=own["session"], card=card)
            except Exception as exc:
                return {"ok": False, "code": "failed", "detail": str(exc)}
        elif self.ask_user is None:
            return {"ok": False, "code": "needs_confirmation"}
        else:  # no session to pause: the client's confirmation window asks
            if model:
                card["detail"] += f"\nModelo: {model}"
            self._spawn(self._propose(card, handoff, project, task, extra))
        return {"ok": True, "asked": True}

    async def _code_offer(self, project: str, task: T.Task) -> dict:
        """What the session of a task can write its code with; nothing if it has none yet."""
        own = self._own(project, task, await self._sessions())
        return await self._offer(own["session"]) if own else {"models": [], "current": None}

    def _settled(self, project: str, task: T.Task, handoff: dict) -> bool:
        """The user already said yes to this: the documents approved, as they are, and nothing
        else but them in the handoff. Asking again would be asking twice."""
        documents = self.review_parts(project, task.id)
        if not documents or not self.approved(project, task.id) or not self.agreed(project, task):
            return False
        context = handoff.get("context_file")
        folder, change = self.files.folder(project, task.id), self.change_dir(project, task.id)
        return not context or any(
            Path(context).expanduser().resolve().is_relative_to(Path(root).resolve())
            for root in (folder, change)
            if root
        )

    async def _cannot_start(self, project: str, task: T.Task, proposal: dict) -> dict | None:
        """Why the code of a task cannot start now, told before anything moves."""
        if missing := T.handoff_problems(proposal["handoff"]):
            return {"ok": False, "code": "invalid_handoff", "missing": missing}
        if task.meta.get("tipo") != "hacer" and not self.approved(project, task.id):
            return {"ok": False, "code": "analysis_not_approved"}
        if proposal.get("flow") and self._flow(proposal["flow"]) is None:
            return {"ok": False, "code": "invalid_value", "detail": "unknown flow"}
        own = self._own(project, task, await self._sessions())
        if f"{project}/{task.id}" in self._moving:
            return {"ok": False, "code": "busy"}
        if not own or proposal.get("flow"):
            return None
        if own.get("question"):
            return {"ok": False, "code": "waiting_answer", "question": own["question"]}
        if own.get("busy"):
            return {"ok": False, "code": "busy"}
        wanted = (proposal.get("profile") or "").casefold()
        if wanted and wanted not in (
            str(own.get("profileName") or "").casefold(), str(own.get("profileId") or "").casefold()
        ):  # fmt: skip
            return {"ok": False, "code": "other_agent", "profile": own.get("profileName")}
        if model := proposal.get("chosen"):
            offer = await self._offer(own["session"])
            if Q.match_model(offer["models"], model) is None:
                return {"ok": False, "code": "model_unavailable", **offer}
        return None

    def _proposal(self, project: str, task_id: str, handoff: dict, source: dict) -> dict:
        keys = ("level", "flow", "cwd", "profile", "model", "model_reason", "chosen")
        return {"handoff": handoff, **{k: source[k] for k in keys if source.get(k)},
                "approved": self._approval_mark(project, task_id)}  # fmt: skip

    async def _launch(self, project: str, task: T.Task, proposal: dict) -> dict:
        """Starts it without holding who asked: compacting takes its time. If it fails, a notice
        says so and the proposal stays."""
        ref = f"{project}/{task.id}"
        if ref in self._moving:
            return {"ok": False, "code": "busy"}
        self._moving.add(ref)
        self._spawn(self._start_accepted(project, task, proposal))
        await self.changed()
        return {"ok": True, "starting": True, "session": task.meta.get("sesion")}

    async def _propose(self, card, handoff, project, task, extra) -> None:
        """Waits for the user's choice on a card no session holds. Silence keeps it for later."""
        proposal = {"handoff": handoff, **{k: v for k, v in extra.items() if v}}
        if task:
            proposal = self._proposal(project, task.id, handoff, extra)
        try:
            option = await self.ask_user(f"{card['title']}\n{card['detail']}", card["options"])
        except Exception as exc:
            logger.warning("code card not answered | {}", exc)
            option = None
        if option == "reject":
            return
        if option != "accept":
            if task is None:  # «later» needs a place: its own task
                project = GENERAL
                task = self.files.add(project, handoff["objective"], tipo="hacer")
                proposal["approved"] = self._approval_mark(project, task.id)
            self._keep(project, task.id, proposal)
        elif task is None:
            out = await self.open_code(proposal["handoff"], extra=proposal)
            if not out["ok"]:
                await self._notify("task_code", handoff["objective"], f"No arrancó: {out['code']}")
            elif out.get("warning"):
                await self._other_model(handoff["objective"], handoff["objective"], proposal, out)
        else:
            await self._launch(project, task, proposal)
        await self.changed()

    def _keep(self, project: str, task_id: str, proposal: dict) -> None:
        with self.editing(project, task_id) as state:
            state["deferred"] = proposal

    async def _start_accepted(self, project: str, task: T.Task, proposal: dict) -> None:
        ref = f"{project}/{task.id}"
        try:
            out = await self.open_code(proposal["handoff"], project, task, proposal)
        finally:
            self._moving.discard(ref)
        if out.get("warning"):
            await self._other_model(task.id, task.title, proposal, out, ref)
        if not out["ok"]:
            self._keep(project, task.id, {k: v for k, v in proposal.items() if k != "request"})
            text = (
                f"{task.title}: el código no arrancó ({out['code']}) y su sesión sigue en "
                "análisis. El encargo "
            )
            listed = await self._sessions()  # empty: the host is away, there is nothing to compare
            known = self._coded(listed, [ref]) if listed else None
            await self._notify(
                "task_code", task.id, text + "sigue guardado: «Empezar el código».", ref,
                sessions=known,
            )  # fmt: skip
        await self.changed()

    async def _other_model(self, key: str, title: str, proposal: dict, out: dict, ref=None) -> None:
        wanted = proposal.get("chosen") or proposal.get("model")
        text = f"{title}: el modelo «{wanted}» no está disponible; trabaja con {out['modelInUse']}."
        await self._notify("task_model", key, text, ref)

    # ── What the sessions do ────────────────────────────────────────────────

    def on_event(self, msg: dict) -> None:
        ev = msg.get("ev")
        if ev == "request" and (msg.get("request") or {}).get("kind") == "question":
            self._spawn(self._asked(msg["request"]))
        elif ev == "resolved":
            self._spawn(self._resolved(msg))
        elif ev == "criterion":
            self._spawn(self._claimed(msg))
        elif ev == "notice":
            self._spawn(self._finished(msg.get("notice") or {}))
        elif ev in ("sessions", "closed"):
            self._spawn(self._moved())

    async def _moved(self) -> None:
        await self.pump()
        await self.changed()

    async def _asked(self, question: dict) -> None:
        """A card of a session of a task: whether it can be offered yet, and what it approves."""
        found = self.linked_task(question.get("session"))
        if found is None or str(question.get("turn") or "").startswith("flow-"):
            return  # a flow's stage: its engine judges it
        project, task = found
        card = question.get("card") or {}
        kind, handoff = card.get("kind"), card.get("handoff")
        protected = any(
            s.get("session") == question["session"] and s.get("kind") == "task"
            for s in await self._sessions()
        )
        analysis = kind in Q.ANALYSIS and (protected or bool(handoff))
        self.asked[question["id"]] = {**question, "protected": protected, "analysis": analysis}
        coding = kind == "code" and handoff and protected
        if not (analysis or coding):
            return
        if missing := self._not_ready(project, task, card):
            self.asked.pop(question["id"], None)
            await self.core.call(
                "dismiss", request=question["id"], message=f"Aún no se puede: {missing}"
            )
            return
        if analysis:  # what they are being shown: approving is of this, not of what comes later
            with self.editing(project, task.id) as state:
                # Asked again after a restart, it keeps the mark of when it was first shown.
                mark = (state.get("shown") or {}).get(question["id"])
                state["shown"] = {question["id"]: mark or self._approval_mark(project, task.id)}
        else:
            proposal = self._proposal(project, task.id, handoff, card)
            if not card.get("flow") and self._settled(project, task, handoff):
                self.asked.pop(question["id"], None)  # already approved: nobody is asked twice
                await self._launch(project, task, {**proposal, "request": question["id"]})
                return
            with self.editing(project, task.id) as state:
                state["proposal"] = {"question": question["id"], **proposal}
        await self.changed()

    def _not_ready(self, project: str, task: T.Task, card: dict) -> str | None:
        """What is missing before the user can be asked to approve this card."""
        handoff, just_do = card.get("handoff"), task.meta.get("tipo") == "hacer"
        if handoff and (missing := T.handoff_problems(handoff)):
            return f"al encargo le falta {', '.join(missing)}."
        if card.get("kind") in Q.ANALYSIS:
            if missing := self.missing_documents(project, task.id):
                return f"falta escribir {' y '.join(missing)} en la carpeta de la tarea."
            if handoff and not (just_do or card.get("criteria") or self.agreed(project, task)):
                return "la tarjeta debe llevar los criterios de aceptación en `criteria`."
            return None
        if not just_do and not self.approved(project, task.id):
            return "el análisis no está aprobado. Pide antes la revisión con una tarjeta `review`."
        if not self.agreed(project, task):
            return (
                "el usuario no ha aceptado los criterios de aceptación. Muéstraselos en una "
                "tarjeta `review` con `criteria` y `handoff`."
            )
        if self.state(project, task.id).get("deferred"):
            return "el usuario dejó este código para después. Espera a que lo pida."
        return None

    async def _resolved(self, msg: dict) -> None:
        question = self.asked.pop(msg.get("request"), None)
        if question is None:
            return
        found = self.linked_task(question.get("session"))
        if found is None:
            return
        project, task = found
        card, option = question.get("card") or {}, msg.get("option")
        kind, handoff = card.get("kind"), card.get("handoff")
        by_user = msg.get("by") == "user"
        approved = by_user and option in Q.APPROVALS
        later = by_user and option == "later" and bool(handoff)
        chosen = {"chosen": msg["model"]} if msg.get("model") else {}
        if by_user and option == "change":
            self._corrected(project, task.id, "analysis")
        if kind == "code":
            with self.editing(project, task.id) as state:  # the first engine takes it
                proposal = state.get("proposal")
                if not proposal or proposal.pop("question", None) != question["id"]:
                    return
                del state["proposal"]
                proposal |= chosen
                if later:
                    state["deferred"] = proposal
            if approved:
                await self._launch(project, task, proposal)
        elif kind == "plan" and approved:
            await self._agree(project, task, card)
        elif question["analysis"] and (approved or later):
            changed = self._changed_since(project, task.id, question["id"])
            with self.editing(project, task.id) as state:  # the first engine takes it
                if (state.get("shown") or {}).pop(question["id"], None) is None:
                    return
            if changed and not self.approved(project, task.id):  # not what they saw
                await self._show_again(project, task, question["session"])
                return
            self._accept_all(project, task.id)
            if card.get("criteria"):
                await self._agree(project, task, card, run=not handoff)
            if handoff:
                proposal = self._proposal(project, task.id, handoff, {**card, **chosen})
                if later:
                    self._keep(project, task.id, proposal)
                elif question["protected"]:
                    await self._launch(project, task, proposal)
        await self.changed()

    async def _show_again(self, project: str, task: T.Task, session: str) -> None:
        text = "los documentos cambiaron tras mostrarse la tarjeta, así que no quedan aprobados"
        with contextlib.suppress(Exception):
            await self.core.call(
                "prompt", id=session, turnId=f"turn-review-{int(time.time() * 1000)}",
                content=f"No empieces: {text}. Muestra otra vez la tarjeta `review` completa, con "
                "lo que hay escrito ahora, y di qué cambió.",
            )  # fmt: skip
        await self._notify(
            "task_stale", f"stale-{task.id}", f"{task.title}: {text}. Se vuelve a pedir.",
            f"{project}/{task.id}",
        )  # fmt: skip
        await self.changed()

    async def _agree(self, project: str, task: T.Task, card: dict, run: bool = True) -> None:
        """The user accepted a card with criteria: they become the checklist, their commands may
        run and, unless the code starts now (`run`), the ones that are new do."""
        criteria, detail = card.get("criteria") or [], card.get("detail") or ""
        if criteria:
            path = self.files.folder(project, task.id) / T.CHECKLIST
            with self.files.locked(project):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(T.write_checklist(criteria, _read(path)), encoding="utf-8")
            commands = [c["command"] for c in criteria if c.get("command")]
        else:
            commands = T.commands_in(detail)
        with self.editing(project, task.id) as state:
            if not (criteria or commands or T.BY_USER in detail):
                return  # a plan of steps: it agrees no criteria, nor takes back the ones there are
            new = set(commands) - set(state.get("commands") or [])
            state["commands"], state["agreed"] = commands, True
            judge = state.pop("unaccepted", None)  # a check stopped there to ask for this
        await self.changed()
        if not run:
            return
        if judge is not None:
            report = await self.check(project, task.id, judge=judge)
            await self._offer_close(project, task.id, report, worked=True)
        elif new:
            await self.check(project, task.id, judge=False, only=new, send=False)
            await self._offer_close(project, task.id)

    # ── Work tracking ───────────────────────────────────────────────────────

    def link(self, project: str, task_id: str, session: dict) -> None:
        sid = session["session"]
        for other, task in self._all():
            if (other, task.id) != (project, task_id) and self._linked_entry(other, task.id, sid):
                with self.editing(other, task.id) as state:
                    state["sessions"] = [x for x in state["sessions"] if x["id"] != sid]
        with self.editing(project, task_id) as state:
            entries = state.setdefault("sessions", [])
            entry = next((x for x in entries if x["id"] == sid), None)
            if entry is None:
                entries.append(entry := {"id": sid, "since": time.time()})
            for key, source in (("cwd", "cwd"), ("conversation", "sessionId")):
                if session.get(source):
                    entry[key] = session[source]

    def _linked_entry(self, project: str, task_id: str, sid: str) -> dict | None:
        entries = self.state(project, task_id).get("sessions") or []
        return next((x for x in entries if x["id"] == sid), None)

    def require_for_flow(self, ref: str | None) -> dict | None:
        if not ref:
            return {"error": "task_required", "openTasks": self._open_tasks(None)}
        try:
            self.resolve(ref)
        except TaskError as exc:
            return {"error": exc.code, "matches": exc.matches}
        return None

    def attach_run(self, project: str, task_id: str, run_id: str) -> None:
        with self.editing(project, task_id) as state:
            runs = state.setdefault("runs", [])
            if run_id not in runs:
                runs.append(run_id)

    def attach_run_to(self, ref: str, run_id: str) -> None:
        project, task = self.resolve(ref)
        self.attach_run(project, task.id, run_id)

    def _runs_of(self, project: str, task_id: str) -> list:
        runs = getattr(self.flows, "runs", {})
        return [runs[r] for r in self.state(project, task_id).get("runs") or [] if r in runs]

    def _run_sessions(self, project: str, task_id: str) -> set[str]:
        return {
            s for run in self._runs_of(project, task_id) for s in self.flows._brief(run)["sessions"]
        }

    def linked_task(self, sid: str) -> tuple[str, T.Task] | None:
        return next(
            (x for x in self._all()
             if x[1].meta.get("sesion") == sid or self._linked_entry(x[0], x[1].id, sid)
             or sid in self._run_sessions(x[0], x[1].id)),
            None,
        )  # fmt: skip

    def project_of(self, *folders: str | None) -> str | None:
        routes = sorted(self._card_routes().items(), key=lambda r: -len(r[1]))
        for folder in filter(None, folders):
            path = Path(folder).expanduser().resolve()
            for name, route in routes:
                if path.is_relative_to(Path(route).resolve()):
                    return name
        return None

    def _open_tasks(self, project: str | None, like: str | None = None) -> list[str]:
        return [f"{p}/{t.id}: {t.title}" for p, t in self._all()
                if project in (None, p) and (like is None or alike(like, t.title))]  # fmt: skip

    async def _target(self, name: str, args: dict) -> dict:
        if name == "acp_create_session":
            return {"cwd": args.get("cwd")}
        sid = args.get("session")
        return next(
            (s for s in await self._sessions()
             if (s.get("session") == sid if sid else s.get("isActive"))),
            {},
        )  # fmt: skip

    async def gate(self, name: str, args: dict) -> dict | None:
        ref = args.get("task")
        if name == "acp_create_session" and ref and ref != "none":
            # A task has one session, whoever asks for it: the same way as `task` start.
            wanted = {k: args.get(k) for k in ("model", "profile")}
            out = await self.act(
                {"action": "start", "ref": ref, "note": args.get("message"), **wanted},
                by_user=self.user_ordering(),
            )
            if out.get("existed") and args.get("message") and not out.get("needs_model"):
                out["detail"] = "The task already has its session: send this with acp_send."
            return {"success": out["ok"], **({} if out["ok"] else {"error": out["code"]}), **out}
        if name == "acp_create_session" and not args.get("message"):
            return None
        if name == "acp_send" and (args.get("waitForResponse") or args.get("purpose") == "answer"):
            return None
        target = await self._target(name, args)
        if ref and ref != "none":
            try:
                project, task = self.resolve(ref)
            except TaskError as exc:
                return {"success": False, **_error(exc)}
            sid = target.get("session")
            linked = bool(sid and self._linked_entry(project, task.id, sid))
            own = self._own(project, task, await self._sessions())
            if own and sid != own["session"] and not linked and (
                sid not in self._run_sessions(project, task.id)
            ):  # fmt: skip
                return {
                    "success": False,
                    "error": "use_task_session",
                    "session": own["session"],
                    "detail": "This task already has its session: repeat with it.",
                }
            if (name == "acp_send" and sid and not linked and target.get("used")
                    and not target.get("default") and not args.get("reuse")
                    and target.get("task") != f"{project}/{task.id}"):  # fmt: skip
                return {"success": False, "error": "new_session_preferred", "session": sid,
                        "detail": "A new task starts in a new session. Reuse this one only if "
                        "its conversation already holds most of what the task needs: then "
                        "repeat with reuse=true."}  # fmt: skip
            if not linked:
                _hand_context(name, args, self.context_paths(project, task.id))
            return None
        if target.get("session") and self.linked_task(target["session"]):
            return None
        if target.get("kind") in ("task", "code") and target.get("task"):
            return None
        project = self.project_of(target.get("repo"), target.get("cwd"))
        if ref == "none":
            return None
        return {"success": False, "error": "task_required", "project": project,
                "openTasks": self._open_tasks(project)}  # fmt: skip

    async def track(self, name: str, args: dict, result: dict) -> None:
        ref = args.get("task")
        if not ref or ref == "none" or result.get("success") is False or result.get("error"):
            return
        sid = result.get("session") or args.get("session")
        if not sid:
            sid = (await self._target(name, args)).get("session")
        session = next((s for s in await self._sessions() if s.get("session") == sid), None)
        if session is None:
            return
        project, task = self.resolve(ref)
        self.link(project, task.id, session)
        await self.changed()

    async def _record(self, project: str, task: T.Task, session: dict, turn, text: str) -> bool:
        sid = session.get("session")
        entry = self._linked_entry(project, task.id, sid) or {}
        files = []
        if entry.get("since") or session.get("kind") == "code":
            files = await _changed_files(session.get("cwd"), entry.get("since") or 0)
        with self.editing(project, task.id) as state:
            recorded = state.setdefault("recorded", [])
            if turn in recorded:
                return False
            recorded.append(turn)
            if files:
                state["files"] = sorted({*(state.get("files") or []), *files})
        folder = self.files.folder(project, task.id)
        folder.mkdir(parents=True, exist_ok=True)
        summary = text.strip()
        if len(summary) > PROGRESS_CAP:
            summary = summary[:PROGRESS_CAP].rstrip() + "…"
        with open(folder / PROGRESS, "a", encoding="utf-8") as log:
            log.write(f"\n## {datetime.now():%Y-%m-%d %H:%M} · {sid}\n\n{summary}\n")
        return True

    async def _track_turn(self, notice: dict, session: dict) -> None:
        turn = notice.get("turnId")
        response = str(notice.get("response") or "")
        found = self._work_of(session)
        if found and not await self._record(*found, session, turn, response):
            return
        if found:
            with self.editing(found[0], found[1].id) as state:
                kind = session.get("kind")
                coding = kind == "code" or (kind != "task" and state.get("approved_at"))
                stage = self._note_stage(state, "code" if coding else "analysis")
                T.add_spent(stage, notice.get("spent") or {})
            await self.changed()

    def _work_of(self, session: dict) -> tuple[str, T.Task] | None:
        found = self.linked_task(session.get("session"))
        if found is None and session.get("task"):
            with contextlib.suppress(TaskError):
                found = self.resolve(session["task"])
        return found

    async def cover(self, sid: str) -> str:
        """The open tasks the result of `sid` may cover, to say in that same notice."""
        sessions = await self._sessions()
        session = next((s for s in sessions if s.get("session") == sid), None)
        if session is None or session.get("kind") == "task":
            return ""
        found = self._work_of(session)
        project = found[0] if found else self.project_of(session.get("repo"), session.get("cwd"))
        pending = self._open_tasks(project) if project else []
        if found and self.points(found[0], found[1].id):  # its criteria say when, and its card
            pending = [x for x in pending if not x.startswith(f"{found[0]}/{found[1].id}: ")]
        if not pending:
            return ""
        return (
            f"Tareas abiertas de {project}:\n" + "\n".join(pending) + "\n"
            "Si este resultado cubre por completo alguna, propón completarla con `task` "
            "complete; si no, no las menciones."
        )

    async def _finished(self, notice: dict) -> None:
        """A coding session of a task ended its turn: its result goes back to the task, once."""
        sid, turn = notice.get("session"), notice.get("turnId")
        sessions = await self._sessions()
        code = next((s for s in sessions if s.get("session") == sid), None)
        if code:
            await self._track_turn(notice, code)
        done = F.status_verdict(str(notice.get("response") or "")).verdict == "done"
        if code and code.get("kind") == "task" and done and not notice.get("question"):
            if found := self.linked_task(sid):
                report = await self.check(found[0], found[1].id)
                await self._offer_close(found[0], found[1].id, report, worked=True)
            return
        if not code or code.get("kind") != "code" or not code.get("task"):
            return
        try:
            project, task = self.resolve(code["task"])
        except TaskError:
            return
        for number in notice.get("marks") or []:  # the ones no engine was there to hear
            self._claim_point(project, task.id, number)
        if notice.get("question"):
            return
        response, ended = str(notice.get("response") or ""), notice.get("stopReason") == "end_turn"
        with self.editing(project, task.id) as state:
            returned = (state.get("returned") or {}).get(sid)
            delivered = state.setdefault("delivered", [])
            if turn in delivered or not (ended or returned):
                return
            delivered.append(turn)
            if len(delivered) > 1 and not str(turn).startswith("turn-criteria-"):
                entry = self._note_stage(state, "code")
                entry["corrections"] = entry.get("corrections", 0) + 1
            state["code_cwd"] = code.get("cwd")
            state.setdefault("unsent", {})[turn] = {
                "session": sid, "response": response, "pid": os.getpid()
            }  # fmt: skip
        await self._review_turn(project, task, sid, turn, response)

    async def _resume_results(self) -> None:
        """Results whose checks were cut with the process that ran them."""
        for project, task in self._all():
            for turn, kept in list((self.state(project, task.id).get("unsent") or {}).items()):
                own = kept.get("pid") == os.getpid()
                if turn in _REVIEWING if own else _alive(kept.get("pid")):
                    continue  # someone is on it
                with self.editing(project, task.id) as state:
                    if (state.get("unsent") or {}).get(turn) != kept:
                        continue
                    state["unsent"][turn] = {**kept, "pid": os.getpid()}
                await self._review_turn(project, task, kept["session"], turn, kept["response"])

    async def _review_turn(self, project, task, sid: str, turn: str, response: str) -> None:
        _REVIEWING.add(turn)
        try:
            await self._review(project, task, sid, turn, response)
        finally:
            _REVIEWING.discard(turn)

    async def _review(self, project, task, sid: str, turn: str, response: str) -> None:
        """A turn of code is over: every accepted command runs again, what nobody marked goes
        back to the agent once, and the result reaches the task with what fails."""
        unmarked = [
            p for p in self.points(project, task.id) if p["state"] == "open" and not p["by_user"]
        ]
        report = await self.check(project, task.id, again=True, judge=False, send=False)
        done = {p["text"] for p in self.points(project, task.id) if p["done"]}
        unmarked = [p for p in unmarked if p["text"] not in done]
        with self.editing(project, task.id) as state:
            returned = state.setdefault("returned", {})
            first = returned.pop(sid, None)
        if self._running_flow(project, task.id):
            unmarked = []  # its stages go on: the flow's judge is who sends work back
        if unmarked and first is None:
            if await self._return_unmarked(project, task.id, sid, unmarked, response):
                with self.editing(project, task.id) as state:
                    state.get("unsent", {}).pop(turn, None)
                return
        if unmarked:
            listed = "; ".join(p["text"] for p in unmarked)
            await self._notify(
                "task_criteria", f"criteria-{turn}",
                f"{task.title}: el agente terminó sin marcar estos criterios: {listed}",
                f"{project}/{task.id}",
            )  # fmt: skip
        result = T.result(response)
        said = ""
        if first and result["unvalidated"]:  # it only marked, or said why not
            result, said = T.result(first), response.strip()[-1500:]
        mark = " (sin validar)" if result["unvalidated"] else ""
        text = (
            f"Resultado de la sesión de código {sid}{mark}. Actualiza resumen.md con él; el "
            "checklist lo lleva Eurus.\n"
            f"Cambió: {result['changed']}\nValidado: {result['validated'] or 'nada'}\n"
            f"Falta: {result['pending'] or 'nada'}\n"
            f"Desviaciones: {result['deviations'] or 'ninguna'}"
        ) + (f"\nSobre los criterios sin marcar: {said}" if said else "")
        if task.meta.get("sesion") == sid:  # it is its own result: only what fails goes back
            await self._send_fixes(project, task, report, turn)
        else:
            await self._send_back(project, task.id, report, result=text, turn=turn)
        points = self.points(project, task.id)
        with self.editing(project, task.id) as state:
            state.get("unsent", {}).pop(turn, None)
            validated = sum(p["done"] for p in points)
            self._note_stage(state, "code", result=f"{validated}/{len(points)} criterios")
        await self.changed()
        await self._offer_close(project, task.id, report)

    async def _send_fixes(self, project: str, task: T.Task, report: dict, turn: str) -> None:
        """What its code does not pass, to the session that wrote it; after a few times in a row
        the user is told instead, or it would go round forever."""
        failed = [f["point"] for f in report["failed"] if not f.get("broken")]
        with self.editing(project, task.id) as state:
            times = state.get("fixes", 0) + 1 if failed else 0
            state["fixes"] = times
        if times > REJECTIONS:
            text = f"{task.title}: tras {REJECTIONS} intentos no pasan: {'; '.join(failed)}"
            await self._notify("task_result", turn, text, f"{project}/{task.id}")
            return
        await self._send_back(project, task.id, report, turn=turn)

    async def _return_unmarked(self, project, task_id, sid, unmarked, response) -> bool:
        """Once: mark them or say why not. Its result waits for that turn."""
        numbers = {p["text"]: n for n, p in enumerate(self.points(project, task_id), 1)}
        listed = "\n".join(f"{numbers.get(p['text'], '?')}. {p['text']}" for p in unmarked)
        with self.editing(project, task_id) as state:  # before: its turn may end at once
            state.setdefault("returned", {})[sid] = response or "-"
        try:
            sent = await self.core.call(
                "prompt", id=sid, turnId=f"turn-criteria-{int(time.time() * 1000)}",
                content="Terminaste sin marcar estos criterios de aceptación:\n" + listed + "\n"
                "Si están hechos, escribe `Criterio N: hecho` en su propia línea para cada uno. Si "
                "no, termínalos y márcalos, o di por qué no se pueden hacer. Acaba con el bloque "
                "`eurus-result` completo.",
            )  # fmt: skip
            failed = sent.get("error")
        except Exception as exc:
            failed = str(exc)
        if failed:
            logger.warning("unmarked criteria not returned | {} | {}", sid, failed)
            with self.editing(project, task_id) as state:
                state.get("returned", {}).pop(sid, None)
        return not failed

    def _running_flow(self, project: str, task_id: str) -> bool:
        return any(r.status in ("running", "paused") for r in self._runs_of(project, task_id))

    # ── Live criteria ───────────────────────────────────────────────────────

    def _claim_point(self, project: str, task_id: str, number) -> dict | None:
        """The agent says criterion `number` is done: to be validated, never validated. The
        user's own are not the agent's to mark."""
        points = self.points(project, task_id)
        if type(number) is not int or not 1 <= number <= len(points):
            return None
        point = points[number - 1]
        if point["by_user"] or point["done"]:
            return None
        self._settle(project, task_id, point, claimed=True)
        return point

    async def _claimed(self, msg: dict) -> None:
        """A mark as it is written: shown now, and its command runs now."""
        try:
            project, task = self.resolve(str(msg.get("task") or ""))
        except TaskError:
            return
        with self.editing(project, task.id) as state:  # the first engine takes it
            heard = state.setdefault("heard", [])
            if msg.get("key") in heard:
                return
            state["heard"] = [*heard, msg.get("key")][-50:]
        point = self._claim_point(project, task.id, msg.get("number"))
        if point is None:
            return
        await self.changed()
        if not point["command"]:
            return
        session = next(
            (s for s in await self._sessions() if s.get("session") == msg.get("session")), {}
        )
        with self.editing(project, task.id) as state:
            state["code_cwd"] = session.get("cwd") or state.get("code_cwd")
        await self.check(
            project, task.id, judge=False, only={point["command"]}, send=False,
            reopen=False, turn=msg.get("turnId"),
        )  # fmt: skip

    # ── Closing from the chat ───────────────────────────────────────────────

    async def _can_close(self, project: str, task_id: str, worked: bool) -> bool:
        points, state = self.points(project, task_id), self.state(project, task_id)
        if not points or not (worked or state.get("delivered")):
            return False
        if any(not p["done"] and not p["by_user"] for p in points):
            return False
        ref = f"{project}/{task_id}"
        if ref in self._closing or self.ask_user is None or self._running_flow(project, task_id):
            return False
        if state.get("offered") == self._checklist_mark(project, task_id):
            return False
        return not await self._coding(ref)

    async def _coding(self, ref: str) -> bool:
        return any(
            s.get("kind") == "code" and s.get("task") == ref and s.get("busy")
            for s in await self._sessions()
        )

    def _checklist_mark(self, project: str, task_id: str) -> str:
        return T.digest(_read(self.files.folder(project, task_id) / T.CHECKLIST))

    async def _offer_close(self, project, task_id, report=None, worked=False) -> None:
        """The card that closes the task, once per state of its checklist: only the user's
        criteria may be missing, and every command has just passed (`report` counts when it ran
        them all)."""
        if not await self._can_close(project, task_id, worked):
            return
        if report is None or not report["full"]:
            report = await self.check(project, task_id, again=True, judge=False)
        clean = not (report["failed"] or report["not_accepted"])
        if not clean or not await self._can_close(project, task_id, worked):
            return
        task = next((t for t in self.files.read(project)[0] if t.id == task_id), None)
        if task is None:
            return
        mark, ref = self._checklist_mark(project, task_id), f"{project}/{task_id}"
        with self.editing(project, task_id) as state:
            if state.get("offered") == mark:
                return
            state["offered"] = mark
        self._closing.add(ref)
        self._spawn(self._ask_finish(project, task))

    async def _ask_finish(self, project: str, task: T.Task) -> None:
        points, ref = self.points(project, task.id), f"{project}/{task.id}"
        left = [p["text"] for p in points if not p["done"]]
        detail = f"Criterios validados: {len(points) - len(left)} de {len(points)}."
        if left:
            detail += "\nTe falta comprobar:\n" + "\n".join(f"- {x}" for x in left)
        options = [{"id": "accept", "label": "Completar la tarea"},
                   {"id": "reject", "label": "Todavía no"}]  # fmt: skip
        option = None
        try:
            option = await self.ask_user(f"¿Completar «{task.title}»?\n{detail}", options)
            if option == "accept":
                if await self._coding(ref):  # started while the card waited: not to be cut
                    out = {"ok": False, "code": "busy"}
                else:  # its own session may still be noting the result down
                    out = await self.act({"action": "complete", "ref": ref, "stop": True}, True)
                if not out["ok"] and out["code"] != "already_done":
                    option = None
                    text = f"{task.title}: no se completó ({out['code']})."
                    await self._notify("task_close", f"close-{ref}", text, ref)
        except Exception as exc:
            logger.warning("close card not answered | {}", exc)
        finally:
            self._closing.discard(ref)
        if option is None:  # nobody chose: it may come out again
            with contextlib.suppress(TaskError), self.editing(project, task.id) as state:
                state.pop("offered", None)

    # ── Checks and judge ────────────────────────────────────────────────────

    async def check(
        self, project: str, task_id: str, *, again: bool = False, judge: bool = True,
        only: set | None = None, send: bool = True, reopen: bool = True, turn: str | None = None,
    ) -> dict:  # fmt: skip
        """Accepted commands first; the judge weighs what is left, only here, at closing.
        `again` also runs the ones already validated, `only` just those commands; what fails is
        open again, unless the agent is still working (`reopen=False`, in its `turn`)."""
        async with self._checking.setdefault(f"{project}/{task_id}", asyncio.Lock()):
            if turn and turn in (self.state(project, task_id).get("delivered") or []):
                return {}  # it ended while this waited: its own review runs them all
            report = await self._run_checks(project, task_id, again, judge, only, reopen)
        if send:
            await self._send_back(project, task_id, report, judge=judge)
        await self.changed()
        return report

    def _check_place(self, project: str, task_id: str) -> tuple[str, Callable | None]:
        """Where the commands run: beside the code once there is some (maybe a copy of its own);
        while analysing, unable to write in the project."""
        state, places = self.state(project, task_id), self.places(project, task_id)
        code = state.get("code_cwd")
        if code and Path(code).is_dir():
            return code, None
        if code or self.approved(project, task_id):
            return places["cwd"], None

        def confined(command: str) -> str:
            profile = confine.wrap(
                {"command": "/bin/sh", "args": ["-c"]},
                [*places["protected"], places["cwd"]], places["writable"],
            )  # fmt: skip
            return shlex.join([profile["command"], *profile["args"], command])

        return places["cwd"], confined

    async def _run_checks(self, project, task_id, again, judge, only, reopen) -> dict:
        accepted = set(self.state(project, task_id).get("commands") or [])
        # `full`: every accepted command of the list ran in this pass.
        report: dict = {"passed": [], "failed": [], "not_accepted": [], "yours": [], "full": True}
        cwd, wrap = self._check_place(project, task_id)
        judged, ran = [], {}
        points = self.points(project, task_id)
        for index, point in enumerate(points):
            command = point["command"]
            if point["done"] and not (again and point["validated"] == "comando"):
                report["full"] = report["full"] and point["validated"] != "comando"
                continue
            if only is not None and command not in only:
                report["full"] = False
                continue
            if point["by_user"]:
                report["yours"].append(point["text"])
            elif not command:
                judged.append(index)
            elif command not in accepted:
                report["not_accepted"].append(command)
                if point["done"]:
                    self._settle(project, task_id, point)
            else:
                if command not in ran:
                    async for _, code, output in judging.run_commands(
                        [command], cwd, CHECK_TIMEOUT, wrap=wrap
                    ):
                        ran[command] = code, output
                code, output = ran[command]
                if code == 0:
                    self._settle(project, task_id, point, "comando")
                    report["passed"].append(point["text"])
                    continue
                entry = {"point": point["text"], "command": command, "output": output[-2000:]}
                # 126/127: not something a shell can run.
                if code in (126, 127) or output.startswith("no se pudo ejecutar"):
                    entry["broken"] = True
                report["failed"].append(entry)
                if reopen:
                    self._settle(project, task_id, point)
        if reopen and (report["failed"] or report["not_accepted"]):
            with self.editing(project, task_id) as state:
                state.pop("offered", None)  # something changed: the closing card may come back
        if judge and judged and not report["failed"] and not report["not_accepted"]:
            await self._judge(project, task_id, points, judged, report)
        return report

    async def _send_back(self, project, task_id, report, judge=False, result="", turn="") -> None:
        """What failed returns to the agent, in the same message as the `result` of a coding
        session. A command the user has not accepted, or one that cannot run, stops the task and
        asks instead: sending it back would loop."""
        task = next((t for t in self.files.read(project)[0] if t.id == task_id), None)
        session = task.meta.get("sesion") if task else None
        pending = report["not_accepted"]
        broken = [f for f in report["failed"] if f.get("broken")]
        failed = [f for f in report["failed"] if not f.get("broken")]
        listed = "\n".join(f"- {f['point']}\n{f.get('output') or ''}" for f in failed)
        if not session:
            if result and failed:
                names = "; ".join(f["point"] for f in failed)
                text = f"{task.title if task else task_id}: no pasan estos criterios: {names}"
                await self._notify("task_result", turn, text, f"{project}/{task_id}")
            return
        try:
            if result or (failed and not pending and not broken and not report.get("asked")):
                parts = [result] if result else []
                if failed:
                    fix = "Propón cómo corregirlos." if result else (
                        "Corrígelos y acaba con el bloque `eurus-result`." if turn else
                        "Corrígelos y, al terminar, acaba con «Estado: listo»."
                    )  # fmt: skip
                    parts.append(f"Estos criterios de aceptación no pasan. {fix}\n{listed}")
                text = "\n\n".join(parts)
                kind = "result" if result else "check"
                sent = await self.core.call(
                    "prompt", id=session, content=text,
                    turnId=f"turn-{kind}-{int(time.time() * 1000)}",
                )  # fmt: skip
                if sent.get("error"):
                    await self._notify("task_result", turn or task_id, f"{task.title}: {text}",
                                       f"{project}/{task_id}")  # fmt: skip
            if report.get("asked"):
                return
            if pending:  # accepting a plan card replaces the accepted list: show them all
                commands = [p["command"] for p in self.points(project, task_id) if p["command"]]
                detail = "\n".join(f"- comprobar: `{c}`" for c in commands)
                card = {"kind": "plan", "title": "Aceptar los comandos de comprobación",
                        "detail": f"Hay comandos sin aceptar:\n{detail}",
                        "options": [{"id": "accept", "label": "Aceptar"},
                                    {"id": "reject", "label": "Rechazar"}]}  # fmt: skip
                with self.editing(project, task_id) as state:
                    state["unaccepted"] = judge
                await self.core.call("question", id=session, card=card)
            elif broken:
                detail = "\n".join(f"- {f['point']}: `{f['command']}`" for f in broken)
                card = {"kind": "input", "title": "Hay que corregir un punto del checklist",
                        "detail": f"Su comando no se puede ejecutar:\n{detail}"}  # fmt: skip
                await self.core.call("question", id=session, card=card)
        except Exception as exc:
            logger.warning("check result not delivered | {} | {}", task_id, exc)

    async def _judge(self, project, task_id, points, judged, report) -> None:
        if self._complete is None:
            report["failed"] += [{"point": points[i]["text"], "output": "sin juez"} for i in judged]
            return
        folder = self.files.folder(project, task_id)
        provider, _, model = self.options["judge"].partition("/")
        output = _read(folder / RESUME)
        listed = "\n".join(f"{n}. {points[i]['text']}" for n, i in enumerate(judged, 1))
        verdict, _ = await judging.verdict(
            spec={"provider": provider, "model": model} if model else None,
            llm_for=self._llm_for, complete=self._complete, voice_llm=self._voice_llm,
            prompt=f"Criteria:\n{listed}\n\nOutput of the agent:\n{output}",
            criteria=len(judged), label=f"task={task_id}",
            evidence="\n\n".join(
                f"--- {p}\n{_read(p)[:4000]}" for p in self.documents(project, task_id)
            ),
        )  # fmt: skip
        if verdict.failed or not verdict.criteria:  # nothing is approved without a reading
            report["judge_failed"] = True
            return
        met = [ok for ok, _ in verdict.criteria]
        rejected = []
        with self.editing(project, task_id) as state:
            counts = state.setdefault("rejections", {})
            for n, index in enumerate(judged):
                text = points[index]["text"]
                if n < len(met) and met[n]:
                    continue
                counts[text] = counts.get(text, 0) + 1
                report["failed"].append({"point": text, "output": verdict.reason})
                if counts[text] >= REJECTIONS:
                    rejected.append(text)
        for n, index in enumerate(judged):
            if n < len(met) and met[n]:
                self._settle(project, task_id, points[index], "juez")
                report["passed"].append(points[index]["text"])
        if rejected:
            report["asked"] = True  # the third time the user decides, not the agent
            await self._ask_about(project, task_id, rejected, verdict.reason)

    async def _ask_about(self, project, task_id, points, reason) -> None:
        task = next((t for t in self.files.read(project)[0] if t.id == task_id), None)
        if task is None or not task.meta.get("sesion"):
            return
        card = {"kind": "input", "title": "El juez rechazó tres veces un punto",
                "detail": "\n".join(f"- {p}" for p in points) + f"\n\n{reason}"}  # fmt: skip
        with contextlib.suppress(Exception):
            await self.core.call("question", id=task.meta["sesion"], card=card)

    # ── Due dates ───────────────────────────────────────────────────────────

    async def announce_due(self, now: datetime) -> list[str]:
        """Once per date: the mark is written under the card's lock, so one call wins."""
        found, refs = [], []
        for project in self.files.projects():
            for task in self.files.read(project)[0]:
                when = T.due(task.meta.get("para"))
                if not when or when > now or task.meta.get("avisada") == task.meta["para"]:
                    continue
                with self.editing(project, task.id) as state:
                    if state.get("warned") == task.meta["para"]:
                        continue
                    state["warned"] = task.meta["para"]
                self.files.update(project, task.id, avisada=task.meta["para"])
                refs.append(f"{project}/{task.id}")
                found.append(f"«{task.title}» ({project}), vence {task.meta['para']}")
        if found:
            lines = dict(zip(refs, found, strict=True))
            one = refs[0] if len(refs) == 1 else None
            await self._notify("task_due", found[0], self.due_text(lines), one, refs=lines)
            await self.changed()
        return found

    async def _notify(
        self, kind: str, key: str, text: str, ref: str | None = None, *, refs=None, sessions=None
    ) -> None:
        """`ref` opens the task from the notice. `refs`, the tasks it is about, and `sessions`,
        the ones its task had when the code did not start, let `current` tell if it still holds."""
        if self.queue is not None:
            data = {"refs": refs or ([ref] if ref else []), "sessions": sessions}
            if ref:
                data["ref"] = f"task:{ref}"
            await self.queue.post(Entry("tasks", kind, key, text, data=data))

    async def current(self, entry: Entry) -> bool:
        """Is this notice still true? Not once every task it is about is closed, nor «the code
        did not start» when a session of that task was opened after it."""
        data = entry.data or {}
        refs = data.get("refs") or []
        if refs and not set(refs) & {f"{project}/{task.id}" for project, task in self._all()}:
            return False
        if data.get("sessions") is None:
            return True
        return self._coded(await self._sessions(), refs) <= data["sessions"]

    @staticmethod
    def _coded(sessions: list[dict], refs: list[str]) -> set[str]:
        """The sessions of those tasks that are not their analysis."""
        return {s["session"] for s in sessions if s.get("task") in refs and s.get("kind") != "task"}

    def due_text(self, lines: dict[str, str]) -> str:
        still = {f"{project}/{task.id}" for project, task in self._all()}
        return "Tareas que vencen: " + "; ".join(x for ref, x in lines.items() if ref in still)

    # ── Voice tools ─────────────────────────────────────────────────────────

    async def _task_tool(self, raw_arguments: dict) -> str:
        p, action = dict(raw_arguments), raw_arguments.get("action")
        if action == "list":
            out = await self._voice_list(p)
        elif action == "show":
            out = await self.rpc_get(p)
        else:
            # Who speaks is the turns' word: validations and approvals only in the user's.
            # Eurus' tasks go to the card in use, whoever's turn it is; the app says its own.
            if action == "add":
                p["project"] = p.get("project") or self.active_card() or GENERAL
                p["detail"] = str(p.get("detail") or "").strip() or self._dictated()
                if not p["detail"]:
                    return json.dumps({"ok": False, "code": "detail_required"})
                similar = self._open_tasks(p["project"], like=str(p.get("title") or ""))
                if similar and p.get("new") is not True:
                    refused = _error(TaskError("similar_task", similar))
                    return json.dumps(refused, ensure_ascii=False)
            out = await self.act(p, by_user=self.user_ordering())
        if live_list("task", raw_arguments) and out.get("ok") is not False:
            out = without_empty(out)
        return json.dumps(out, ensure_ascii=False)

    def _dictated(self) -> str:
        said = self.users_words() if self.user_ordering() else ""
        return f"El usuario dijo: «{said}»" if said else ""

    async def _voice_list(self, p: dict) -> dict:
        """The clients' list, whole, with its total and only the project asked for."""
        out = {"ok": True, **await self.rpc_list(p)}
        if wanted := str(p.get("project") or "").strip():
            known = {name.casefold(): name for name in out["projects"]}
            project = known.get(wanted.casefold())
            if project is None:
                return {"ok": False, "code": "unknown_project", "projects": out["projects"]}
            out["project"] = project
            out["tasks"] = [t for t in out["tasks"] if t["project"] == project]
        # An empty list is an answer too: `total: 0` says it once the empty fields go.
        return {**out, "total": len(out["tasks"])}

    async def _code_tool(self, raw_arguments: dict) -> str:
        p = dict(raw_arguments)
        if not p.get("task") and (project := self.project_of(p.get("cwd"))):
            refused = {"ok": False, "code": "task_required", "project": project,
                       "openTasks": self._open_tasks(project)}  # fmt: skip
            return json.dumps(refused, ensure_ascii=False)
        if p.get("task") and not p.get("context_file"):
            with contextlib.suppress(TaskError):
                project, task = self.resolve(p["task"])
                if _read(path := self.files.folder(project, task.id) / CONTEXT):
                    p["context_file"] = str(path)
        return json.dumps(await self.code_start(p), ensure_ascii=False)


def _hand_context(name: str, args: dict, paths: list[str]) -> None:
    if not paths:
        return
    if name == "acp_send":
        args["files"] = [*(args.get("files") or []), *paths]
    elif args.get("message"):
        listed = "\n".join(f"- {p}" for p in paths)
        args["message"] += f"\n\nContexto de la tarea (léelo antes de empezar):\n{listed}"


def _alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
    except (OSError, TypeError, ValueError):
        return False
    return True


async def _git(folder: Path, *args: str) -> str | None:
    try:
        proc = await asyncio.create_subprocess_exec(
            "git", "-C", str(folder), *args,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )  # fmt: skip
        out, _ = await asyncio.wait_for(proc.communicate(), 10)
    except (OSError, TimeoutError):
        return None
    return out.decode(errors="replace") if proc.returncode == 0 else None


async def _changed_files(cwd: str | None, since: float) -> list[str]:
    if not cwd or not Path(cwd).is_dir():
        return []
    root = await _git(Path(cwd), "rev-parse", "--show-toplevel")
    repos = [Path(root.strip())] if root else [p.parent for p in Path(cwd).glob("*/.git")]
    found = []
    for repo in repos:
        status = await _git(repo, "status", "--porcelain", "-z", "--untracked-files=all")
        for line in (status or "").split("\0"):
            if len(line) < 4 or line[2] != " ":
                continue
            path = repo / line[3:]
            if path.is_file() and path.stat().st_mtime >= since:
                found.append(str(path))
    return found


def _error(exc: TaskError) -> dict:
    out = {"ok": False, "code": exc.code}
    if exc.matches:
        out["models" if exc.code == "model_unavailable" else "matches"] = exc.matches
    return out


def _read(path: Path) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, ValueError):
        return ""


def _json_rpc(handler):
    async def call(data) -> str:
        try:
            payload = json.loads(getattr(data, "payload", "") or "{}")
        except ValueError:
            payload = {}
        try:
            result = await handler(payload if isinstance(payload, dict) else {})
        except TaskError as exc:
            result = _error(exc)
        except Exception as exc:
            logger.exception("task rpc failed")
            result = {"ok": False, "code": "failed", "detail": str(exc)}
        return json.dumps(result, ensure_ascii=False)

    return call
