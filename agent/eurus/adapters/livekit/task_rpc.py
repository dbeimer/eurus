"""The task engine: joins the cards (adapters/task_file.py), the ACP host's sessions, the flows
and the voice queue. It serves the `task` and `code_start` tools and the `taskList`, `taskGet`
and `taskAction` RPC, and publishes the `eurus.tasks` attribute. Contract: docs/tasks.md."""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import json
import os
import re
import shlex
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from livekit.agents import function_tool
from loguru import logger

from eurus.adapters.livekit import judging
from eurus.adapters.livekit.factory import build_llm
from eurus.adapters.livekit.llm_text import complete as llm_complete
from eurus.adapters.task_file import GENERAL, TaskError, TaskFiles
from eurus.application import flows as F
from eurus.application import tasks as T
from eurus.application.mailbox import Entry
from eurus.code_agents.host import confine
from eurus.tools.projects_tool import iter_cards

RESUME = "resumen.md"
PROGRESS = "avance.md"
CONTEXT = "contexto.md"
PROGRESS_CAP = 600
STATE = "estado.json"
TICK = 2.0  # hand edits of a card reach the clients within this
DUE_EVERY = 30.0
STARTING_TTL = 120.0  # a claimed turn that never started stops counting
REJECTIONS = 3
CHECK_TIMEOUT = 300
APPROVALS = ("approve", "go", "accept")
LEVELS = ("light", "medium", "high")
SECTIONS = ("Objetivo", "Terminado cuando", "Ya decidido", "Siguiente paso")
RESUME_TEMPLATE = "# {title}\n" + "".join(f"\n## {s}\n" for s in SECTIONS)

TASK_INSTRUCTIONS = """Eres la sesión de la tarea «{title}» (tipo: {type}, ref: {ref}).
Investigas, planeas y escribes documentos y specs. NO escribes código del proyecto: el sistema lo impide. Solo puedes escribir en:
{writable}
Etapas: Análisis, Revisión, Código y Cierre; salta las que no hagan falta.
- Antes de un trabajo largo o un flujo, mira lo necesario, muestra una tarjeta `plan` con los pasos y el checklist (cada punto con `comprobar: \\`comando\\`` o `lo compruebas tú`) y detente. Una consulta simple se responde sin tarjeta.
- Al aceptar el plan, deja esos puntos en {folder}/checklist.md (`- [ ] Punto · comprobar: \\`cmd\\``). No marques ninguno como validado: lo hace Eurus.
- Documentos en {folder}: `resumen.md` siempre, y `plan.md` antes de proponer código (si haces un cambio de OpenSpec, créalo en openspec/changes, enlázalo en resumen.md y no lo repitas en plan.md).
- `resumen.md` lleva Objetivo, Terminado cuando, Ya decidido y Siguiente paso en unas diez líneas. Reescríbelo en cada decisión y al cerrar cada etapa, sin historial.
- Para el código, propón una sesión con una tarjeta `code` que incluya `"handoff": {{"order", "objective", "files", "decisions", "validation", "context_file"}}` (como mucho un archivo de contexto: el tasks.md de la spec o {folder}/contexto.md), y `level` (light, medium, high) y `flow` si aplica.
- Al terminar una etapa, acaba con la línea «Estado: listo»: Eurus comprueba entonces el checklist y te devuelve lo que no pase.
- Para aprobar el análisis usa una tarjeta `review` (archivos) o `analysis` (informe).
"""  # noqa: E501

TASK_TOOL = {
    "name": "task",
    "description": (
        "The user's tasks (lines of the project cards). list (query, done), show (ref), add "
        "(title, project, type, due; start=true when it needs analysis, which opens its own "
        "session without asking), update (ref, title, type, due), complete (only on the user's "
        "yes; stop=true when a session works on it), discard (same rules: close it without doing "
        "it, for old or dropped tasks), reopen, start (open or return its "
        "session), check (run its checklist), link (ref, session), check_point (ref, index), "
        "review_part (ref, file, part, verdict ok|change|explain, text), approve_rest (the "
        "user says the rest is fine), program (open a postponed code session). ref is "
        "'<project>/<id>', an id or words of the title. Errors: unknown_task, ambiguous (ask "
        "which), asked=true (a card asks the user: not done yet), "
        "needs_confirmation (ask them), already_done, "
        "busy (ask whether to stop it), unknown_part, stale_review,  "
        "invalid_value."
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
                "is wanted, why, what is known and decided. Required on add.",
            },
            "files": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Paths of the files that give it context (add, update).",
            },
            "project": {
                "type": "string",
                "description": "Omit for the active card. 'general' only if unrelated to it.",
            },
            "type": {"type": "string", "description": "investigar, analizar, planear, hacer…"},
            "due": {"type": "string", "description": "AAAA-MM-DD or AAAA-MM-DD HH:MM, local."},
            "level": {"type": "string", "enum": ["light", "medium", "high"]},
            "start": {"type": "boolean"},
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

CODE_TOOL = {
    "name": "code_start",
    "description": (
        "Open a clean coding session with a handoff (never the conversation). Requires order "
        "(what the user asked), objective and validation; files, decisions and at most one "
        "context_file. task: its ref, if it has one. user_ordered=true only when the user just "
        "ordered this code in this turn; otherwise they are asked first. A small change goes "
        "without task or spec. flow='software-factory' runs that flow from its build stage. "
        "Errors: invalid_handoff (missing), analysis_not_approved, needs_confirmation (ask the "
        "user and call again with user_ordered), not_ordered."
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
        self._llm_for, self._complete, self._voice_llm = llm_for, complete, voice_llm
        self.ask_user, self.active_card = ask_user, active_card
        self.rev = 0
        self.asked: dict[str, dict] = {}  # question id → question, of task sessions
        self._stamp: tuple = ()
        self._closing: set[str] = set()  # refs with a complete/discard card open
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
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(".tmp")
                tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False))
                os.replace(tmp, path)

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
                out[str(path)] = T.parts(_read(path), spec=path.name == "spec.md")
        return out

    def approved(self, project: str, task_id: str) -> bool:
        state = self.state(project, task_id)
        documents = self.review_parts(project, task_id)
        if documents:
            return not T.pending_parts(documents, state.get("accepted") or {})
        return state.get("analysis_ok") is True

    def brief(self, project: str, task: T.Task, sessions: list[dict], done=False) -> dict:
        ref = f"{project}/{task.id}"
        session = next((s for s in sessions if s.get("session") == task.meta.get("sesion")), None)
        code = [s for s in sessions if s.get("kind") == "code" and s.get("task") == ref]
        state = self.state(project, task.id)
        question = (session or {}).get("question")
        kind = (question or {}).get("card", {}).get("kind")
        stage = None
        if (session or code or state.get("approved_at")) and not done:
            stage = T.stage(
                coding=any(s.get("busy") for s in code),
                approved=self.approved(project, task.id),
                proposal=bool(state.get("proposal") or state.get("deferred")),
                question=kind,
            )
        due = T.due(task.meta.get("para"))
        linked = {x["id"] for x in state.get("sessions") or []} - {task.meta.get("sesion")}
        out = {
            "ref": ref, "title": task.title, "type": task.meta.get("tipo", ""), "project": project,
            "due": task.meta.get("para") if due else None,
            "overdue": bool(due and not done and due <= datetime.now()),
            "stage": stage, "waiting": question, "session": task.meta.get("sesion"),
            "runs": state.get("runs") or [],
            "codeSessions": list(dict.fromkeys(
                [s.get("session") for s in code]
                + [s.get("session") for s in sessions if s.get("session") in linked]
            )),
        }  # fmt: skip
        if session and session.get("busy"):
            out["busy"] = True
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
        return {"tasks": tasks, "projects": self.files.projects()}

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
                {k: v for k, v in p.items() if k != "line"}
                for p in T.checklist(_read(folder / T.CHECKLIST))
            ],
            "documents": [str(p) for p in self.documents(project, task.id)],
            "change": str(change) if change else None,
            "review": review,
            "deferred": state.get("deferred"),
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

    async def _do_start(self, p: dict, by_user: bool) -> dict:
        project, task = self.resolve(p.get("ref"))
        sessions = await self._sessions()
        if any(s.get("session") == task.meta.get("sesion") for s in sessions):
            return await self._result(project, task, session=task.meta["sesion"], existed=True)
        with self.editing(project, task.id) as state:
            state["queued_at"] = state.get("queued_at") or time.time()
            if p.get("level") in LEVELS:
                state["level"] = p["level"]
        warnings = await self.pump()
        task = next(t for t in self.files.read(project)[0] if t.id == task.id)
        state = self.state(project, task.id)
        if error := state.get("start_error"):
            with self.editing(project, task.id) as saved:
                saved.pop("start_error", None)
            return {"ok": False, "code": error}
        queued = "queued_at" in state
        return await self._result(
            project, task, session=task.meta.get("sesion"), queued=queued, warnings=warnings
        )

    async def _do_check_point(self, p: dict, by_user: bool) -> dict:
        project, task = self.resolve(p.get("ref"))
        if not by_user:
            raise TaskError("invalid_value")
        self._mark(project, task.id, p.get("index"), None if p.get("open") else "usuario")
        return await self._result(project, task)

    async def _do_check(self, p: dict, by_user: bool) -> dict:
        project, task = self.resolve(p.get("ref"))
        if p.get("index") is not None:  # the client's checkbox: the user validates that point
            return await self._do_check_point(p, by_user)
        report = await self.check(project, task.id)
        return await self._result(project, task, checks=report)

    def _mark(self, project: str, task_id: str, index, by: str | None) -> None:
        path = self.files.folder(project, task_id) / T.CHECKLIST
        with self.files.locked(project):
            text = _read(path)
            if type(index) is not int or not 0 <= index < len(T.checklist(text)):
                raise TaskError("invalid_value")
            path.write_text(T.mark_point(text, index, by), encoding="utf-8")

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
            ask = "Cambia" if verdict == "change" else "Explícame más"
            words = f"{ask} la parte «{part}» de {name}. {p.get('text') or ''}".strip()
            if not await self._answer_session(task, "review", words):
                raise TaskError("invalid_value")
        else:
            raise TaskError("invalid_value")
        return await self._result(project, task)

    async def _do_approve_rest(self, p: dict, by_user: bool) -> dict:
        project, task = self.resolve(p.get("ref"))
        if not by_user:
            raise TaskError("invalid_value")
        documents = self.review_parts(project, task.id)
        with self.editing(project, task.id) as state:
            accepted = state.setdefault("accepted", {})
            for name, title in T.pending_parts(documents, accepted):
                T.accept(accepted, documents, name, title)
            state["analysis_ok"] = True
        await self._approve_if_complete(project, task)
        return await self._result(project, task)

    async def _approve_if_complete(self, project: str, task: T.Task) -> None:
        if not self.approved(project, task.id):
            return
        with self.editing(project, task.id) as state:
            state["approved_at"] = state.get("approved_at") or time.time()
        await self._answer_session(task, "review", "Todo revisado: apruebo.", option="approve")

    async def _answer_session(self, task: T.Task, kind: str, text: str, option=None) -> bool:
        session = task.meta.get("sesion")
        for s in await self._sessions():
            question = s.get("question")
            if s.get("session") == session and question and question["card"]["kind"] == kind:
                args = {"request": question["id"], "by": "user", "text": text}
                if option:
                    args["option"] = option
                return bool((await self.core.call("respond", **args)).get("ok"))
        return False

    async def _do_program(self, p: dict, by_user: bool) -> dict:
        project, task = self.resolve(p.get("ref"))
        if not by_user:
            raise TaskError("invalid_value")
        proposal = self.state(project, task.id).get("deferred")
        if not proposal:
            raise TaskError("invalid_value")
        if proposal.get("approved") != self._approval_mark(project, task.id):
            raise TaskError("stale_review")  # the analysis changed since it was proposed
        with self.editing(project, task.id) as state:
            state.pop("deferred", None)  # before opening: two clicks open one session
        out = await self.open_code(proposal["handoff"], project, task, proposal)
        if not out["ok"]:
            self._keep(project, task.id, proposal)
            return out
        return await self._result(project, task, session=out.get("session"))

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

    def _model(self, level: str) -> dict:
        profile, _, model = (self.options["models"].get(level) or "").partition("/")
        return {k: v for k, v in (("profile", profile), ("model", model)) if v}

    def _first_message(self, project: str, task: T.Task, places: dict) -> str:
        folder = self.files.folder(project, task.id)
        message = TASK_INSTRUCTIONS.format(
            title=task.text,
            type=task.meta.get("tipo") or "sin tipo",
            ref=f"{project}/{task.id}",
            writable="\n".join(f"- {p}" for p in places["writable"]),
            folder=folder,
        )
        if task.meta.get("sesion"):  # a replacement: the summary, never the old conversation
            listed = "\n".join(f"- {p}" for p in self.documents(project, task.id))
            message += (
                f"\nContinúas una tarea empezada en otra sesión. Resumen:\n"
                f"{_read(folder / RESUME)}\nDocumentos:\n{listed or '- ninguno'}"
            )
        if context := self.context_paths(project, task.id):
            message += "\nContexto de la tarea (léelo antes de empezar):\n"
            message += "\n".join(f"- {p}" for p in context)
        return message

    async def pump(self) -> list[str]:
        """Starts the queued task sessions, oldest first, while there is room."""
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
            try:
                opened = await self.core.call(
                    "open", timeout=120, kind="task", task=f"{project}/{task.id}",
                    message=self._first_message(project, task, places),
                    turnId=f"turn-task-{int(time.time() * 1000)}",
                    **places, **self._model(state.get("level") or "medium"),
                )  # fmt: skip
            except Exception as exc:
                logger.warning("task session not opened | {} | {}", task.id, exc)
                code = str(exc) if str(exc) == "task_confine_unavailable" else "failed"
                with self.editing(project, task.id) as saved:
                    saved.pop("starting_at", None)
                    saved["start_error"] = code
                continue
            self.files.update(project, task.id, sesion=opened["session"])
            with self.editing(project, task.id) as saved:
                saved.pop("starting_at", None)
            if opened.get("modelError"):
                warnings.append("El modelo configurado no está disponible: usa el de por defecto.")
                await self._notify("task_model", task.id, f"{task.title}: {warnings[-1]}")

    async def _claim(self) -> tuple[str, T.Task] | None:
        sessions = await self._sessions()
        busy = sum(1 for s in sessions if s.get("kind") == "task" and s.get("busy"))
        limit = self.options["max_active"]
        self.files.root.mkdir(parents=True, exist_ok=True)
        with open(self.files.root / ".turnos.lock", "w") as lock:  # across calls
            fcntl.flock(lock, fcntl.LOCK_EX)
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
                state["starting_at"] = time.time()
        return project, task

    # ── Coding sessions ─────────────────────────────────────────────────────

    def _approval_mark(self, project: str, task_id: str) -> str:
        documents = self.review_parts(project, task_id)
        return T.digest(json.dumps(documents, sort_keys=True))

    async def open_code(self, handoff: dict, project=None, task=None, extra=None) -> dict:
        """A clean session in its own worktree, with only the handoff."""
        extra = extra or {}
        if missing := T.handoff_problems(handoff):
            return {"ok": False, "code": "invalid_handoff", "missing": missing}
        cwd = self._card_routes().get(project) if project else None
        cwd = cwd or extra.get("cwd")
        if not cwd:
            return {"ok": False, "code": "invalid_handoff", "missing": ["cwd"]}
        ref = f"{project}/{task.id}" if task else None
        flow = extra.get("flow")
        args = {"kind": "code", "cwd": cwd, "isolate": True,
                **self._model(extra.get("level") or "medium")}  # fmt: skip
        if ref:
            args["task"] = ref
        if not flow:
            args["message"] = T.handoff_message(handoff)
            args["turnId"] = f"turn-code-{int(time.time() * 1000)}"
        launch = self._flow(flow) if flow else None
        if flow and launch is None:
            return {"ok": False, "code": "invalid_value", "detail": f"unknown flow {flow}"}
        session = None
        try:
            opened = await self.core.call("open", timeout=120, **args)
            session = opened["session"]
            if launch:
                stage = "build" if "build" in launch.stages else None
                run = await self.flows.launch(
                    launch, {"objective": handoff["objective"]}, cwd=opened.get("cwd") or cwd,
                    stage=stage, note=T.handoff_message(handoff), use=session,
                )  # fmt: skip
                if task is not None:
                    self.attach_run(project, task.id, run.id)
        except Exception as exc:
            logger.warning("coding session not started | {}", exc)
            if session:  # opened but its flow did not start: nothing would ever run in it
                with contextlib.suppress(Exception):
                    await self.core.call("end", id=session)
            return {"ok": False, "code": "failed", "detail": str(exc)}
        return {"ok": True, "session": session, "isolated": bool(opened.get("isolated"))}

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
        extra = {k: p.get(k) for k in ("cwd", "level", "flow")}
        if p.get("user_ordered"):
            if not self.user_ordering():
                return {"ok": False, "code": "not_ordered"}
            out = await self.open_code(handoff, project, task, extra)
            if out["ok"]:
                await self.changed()
            return out
        if task and task.meta.get("tipo") != "hacer" and not self.approved(project, task.id):
            return {"ok": False, "code": "analysis_not_approved"}
        session = task.meta.get("sesion") if task else None
        detail = [handoff["objective"], f"Validación: {handoff['validation']}"]
        detail += [f"Tarea: {task.title} ({project})"] if task else []
        detail += [f"Documento: {handoff['context_file']}"] if handoff.get("context_file") else []
        model = self._model(extra.get("level") or "medium").get("model")
        detail += [f"Modelo: {model or 'el de por defecto'}"]
        detail += [f"Flujo: {extra['flow']}"] if extra.get("flow") else []
        card = {
            "kind": "code", "title": "Escribir el código", "detail": "\n".join(detail),
            "options": [{"id": "accept", "label": "Aceptar"}, {"id": "reject", "label": "Rechazar"},
                        {"id": "later", "label": "Dejar para después"}],
            "handoff": handoff, **{k: v for k, v in extra.items() if v},
        }  # fmt: skip
        if session and any(s.get("session") == session for s in await self._sessions()):
            try:
                await self.core.call("question", id=session, card=card)
            except Exception as exc:
                return {"ok": False, "code": "failed", "detail": str(exc)}
        elif self.ask_user is None:
            return {"ok": False, "code": "needs_confirmation"}
        else:  # no session to pause: the client's confirmation window asks
            self._spawn(self._propose(card, handoff, project, task, extra))
        return {"ok": True, "asked": True}

    async def _propose(self, card, handoff, project, task, extra) -> None:
        """Waits for the user's choice on a card no session holds. Silence keeps it for later."""
        proposal = {"handoff": handoff, **{k: v for k, v in extra.items() if v}}
        if task:
            proposal["approved"] = self._approval_mark(project, task.id)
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
        else:
            await self._start_accepted(project, task, proposal)
        await self.changed()

    def _keep(self, project: str, task_id: str, proposal: dict) -> None:
        with self.editing(project, task_id) as state:
            state["deferred"] = proposal

    async def _start_accepted(self, project: str, task: T.Task, proposal: dict) -> None:
        out = await self.open_code(proposal["handoff"], project, task, proposal)
        if not out["ok"]:
            self._keep(project, task.id, proposal)
            text = f"{task.title}: la sesión de código no arrancó ({out['code']}). La propuesta "
            await self._notify("task_code", task.id, text + "sigue guardada: «Programar».")

    # ── What the sessions do ────────────────────────────────────────────────

    def on_event(self, msg: dict) -> None:
        ev = msg.get("ev")
        if ev == "request" and (msg.get("request") or {}).get("kind") == "question":
            self._spawn(self._asked(msg["request"]))
        elif ev == "resolved":
            self._spawn(self._resolved(msg))
        elif ev == "notice":
            self._spawn(self._finished(msg.get("notice") or {}))
        elif ev in ("sessions", "closed"):
            self._spawn(self._moved())

    async def _moved(self) -> None:
        await self.pump()
        await self.changed()

    async def _task_of(self, session: str) -> tuple[str, T.Task] | None:
        return next((x for x in self._all() if x[1].meta.get("sesion") == session), None)

    async def _asked(self, question: dict) -> None:
        found = await self._task_of(question.get("session"))
        if found is None:
            return
        project, task = found
        self.asked[question["id"]] = question
        card = question.get("card") or {}
        if card.get("kind") != "code" or not card.get("handoff"):
            return
        if task.meta.get("tipo") != "hacer" and not self.approved(project, task.id):
            await self.core.call(
                "dismiss", request=question["id"],
                message="Aún no se puede proponer código: el análisis no está aprobado. "
                "Pide antes la revisión.",
            )  # fmt: skip
            return
        with self.editing(project, task.id) as state:
            state["proposal"] = {
                "question": question["id"], "handoff": card["handoff"], "level": card.get("level"),
                "flow": card.get("flow"), "approved": self._approval_mark(project, task.id),
            }  # fmt: skip
        await self.changed()

    async def _resolved(self, msg: dict) -> None:
        question = self.asked.pop(msg.get("request"), None)
        if question is None:
            return
        found = await self._task_of(question.get("session"))
        if found is None:
            return
        project, task = found
        card = question.get("card") or {}
        kind, option = card.get("kind"), msg.get("option")
        by_user = msg.get("by") == "user"
        approved = by_user and option in APPROVALS
        if kind == "code":
            with self.editing(project, task.id) as state:  # the first engine takes it
                proposal = state.get("proposal")
                if not proposal or proposal.get("question") != question["id"]:
                    return
                del state["proposal"]
                if by_user and option == "later":
                    state["deferred"] = proposal
            if approved:
                await self._start_accepted(project, task, proposal)
        elif kind == "plan" and approved:
            with self.editing(project, task.id) as state:
                state["commands"] = T.commands_in(card.get("detail") or "")
        elif kind in ("review", "analysis") and approved:
            documents = self.review_parts(project, task.id)
            with self.editing(project, task.id) as state:
                accepted = state.setdefault("accepted", {})
                for name, title in T.pending_parts(documents, accepted):
                    T.accept(accepted, documents, name, title)
                state["analysis_ok"] = True
                state["approved_at"] = time.time()
        await self.changed()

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

    def _open_tasks(self, project: str | None) -> list[str]:
        return [f"{p}/{t.id}: {t.title}" for p, t in self._all()
                if project is None or p == project]  # fmt: skip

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
        if name == "acp_create_session" and not args.get("message"):
            return None
        if name == "acp_send" and (args.get("waitForResponse") or args.get("purpose") == "answer"):
            return None
        target = await self._target(name, args)
        ref = args.get("task")
        if ref and ref != "none":
            try:
                project, task = self.resolve(ref)
            except TaskError as exc:
                return {"success": False, **_error(exc)}
            sid = target.get("session")
            linked = bool(sid and self._linked_entry(project, task.id, sid))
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
        sid, turn = session.get("session"), notice.get("turnId")
        response = str(notice.get("response") or "")
        found = self.linked_task(sid)
        if found is None and session.get("task"):
            with contextlib.suppress(TaskError):
                found = self.resolve(session["task"])
        if found and not await self._record(*found, session, turn, response):
            return
        if found:
            await self.changed()
        if notice.get("question") or notice.get("stopReason") != "end_turn":
            return
        if session.get("kind") == "task":
            return
        project = found[0] if found else self.project_of(session.get("repo"), session.get("cwd"))
        if not project or not (pending := self._open_tasks(project)):
            return
        await self._notify(
            "task_cover", f"cover-{turn}",
            f"La sesión {sid} terminó un trabajo en {project}: {response[:PROGRESS_CAP]}\n"
            "Tareas abiertas del proyecto:\n" + "\n".join(pending) + "\n"
            "Si el resultado cubre por completo alguna, propón completarla con `task` "
            "complete. Si no cubre ninguna, no digas nada.",
        )  # fmt: skip

    async def _finished(self, notice: dict) -> None:
        """A coding session of a task ended its turn: its result goes back to the task, once."""
        sid, turn = notice.get("session"), notice.get("turnId")
        sessions = await self._sessions()
        code = next((s for s in sessions if s.get("session") == sid), None)
        if code:
            await self._track_turn(notice, code)
        done = F.status_verdict(str(notice.get("response") or "")).verdict == "done"
        if code and code.get("kind") == "task" and done and not notice.get("question"):
            if found := await self._task_of(sid):
                await self.check(found[0], found[1].id)
            return
        if not code or code.get("kind") != "code" or not code.get("task"):
            return
        if notice.get("question") or notice.get("stopReason") != "end_turn":
            return
        try:
            project, task = self.resolve(code["task"])
        except TaskError:
            return
        with self.editing(project, task.id) as state:
            delivered = state.setdefault("delivered", [])
            if turn in delivered:
                return
            delivered.append(turn)
        result = T.result(str(notice.get("response") or ""))
        mark = " (sin validar)" if result["unvalidated"] else ""
        text = (
            f"Resultado de la sesión de código {sid}{mark}. Actualiza resumen.md y "
            "checklist.md con él; no marques puntos como validados.\n"
            f"Cambió: {result['changed']}\nValidado: {result['validated'] or 'nada'}\n"
            f"Falta: {result['pending'] or 'nada'}\n"
            f"Desviaciones: {result['deviations'] or 'ninguna'}"
        )
        if task.meta.get("sesion"):
            sent = await self.core.call(
                "prompt", id=task.meta["sesion"], content=text,
                turnId=f"turn-result-{int(time.time() * 1000)}",
            )  # fmt: skip
            if sent.get("error"):
                await self._notify("task_result", turn, f"{task.title}: {text}")
        await self.changed()

    # ── Checks and judge ────────────────────────────────────────────────────

    async def check(self, project: str, task_id: str) -> dict:
        """Accepted commands first; the judge weighs what is left, only here, at closing."""
        folder = self.files.folder(project, task_id)
        state = self.state(project, task_id)
        points = T.checklist(_read(folder / T.CHECKLIST))
        accepted = set(state.get("commands") or [])
        report: dict = {"passed": [], "failed": [], "not_accepted": [], "yours": []}
        places = self.places(project, task_id)
        analysing = not self.approved(project, task_id)

        def confined(command: str) -> str:
            profile = confine.wrap(
                {"command": "/bin/sh", "args": ["-c"]},
                [*places["protected"], places["cwd"]], places["writable"],
            )  # fmt: skip
            return shlex.join([profile["command"], *profile["args"], command])

        judged = []
        for index, point in enumerate(points):
            if point["done"]:
                continue
            if point["by_user"]:
                report["yours"].append(point["text"])
            elif not point["command"]:
                judged.append(index)
            elif point["command"] not in accepted:
                report["not_accepted"].append(point["command"])
            else:
                async for command, code, output in judging.run_commands(
                    [point["command"]], places["cwd"], CHECK_TIMEOUT,
                    wrap=confined if analysing else None,
                ):  # fmt: skip
                    if code == 0:
                        self._mark(project, task_id, index, "comando")
                        report["passed"].append(point["text"])
                    else:
                        entry = {"point": point["text"], "command": command,
                                 "output": output[-2000:]}  # fmt: skip
                        # 126/127: not something a shell can run.
                        if code in (126, 127) or output.startswith("no se pudo ejecutar"):
                            entry["broken"] = True
                        report["failed"].append(entry)
        if judged and not report["failed"] and not report["not_accepted"]:
            await self._judge(project, task_id, points, judged, report)
        await self._send_back(project, task_id, report)
        await self.changed()
        return report

    async def _send_back(self, project: str, task_id: str, report: dict) -> None:
        """What failed returns to the agent. A command the user has not accepted, or one that
        cannot run, stops the task and asks instead: sending it back would loop."""
        task = next((t for t in self.files.read(project)[0] if t.id == task_id), None)
        session = task.meta.get("sesion") if task else None
        pending = report["not_accepted"]
        if not session or not (report["failed"] or pending) or report.get("asked"):
            return
        broken = [f for f in report["failed"] if f.get("broken")]
        try:
            if pending:  # accepting a plan card replaces the accepted list: show them all
                text = _read(self.files.folder(project, task_id) / T.CHECKLIST)
                commands = [p["command"] for p in T.checklist(text) if p["command"]]
                detail = "\n".join(f"- comprobar: `{c}`" for c in commands)
                card = {"kind": "plan", "title": "Aceptar los comandos de comprobación",
                        "detail": f"Hay comandos sin aceptar:\n{detail}",
                        "options": [{"id": "accept", "label": "Aceptar"},
                                    {"id": "reject", "label": "Rechazar"}]}  # fmt: skip
                await self.core.call("question", id=session, card=card)
                return
            if broken:
                detail = "\n".join(f"- {f['point']}: `{f['command']}`" for f in broken)
                card = {"kind": "input", "title": "Hay que corregir un punto del checklist",
                        "detail": f"Su comando no se puede ejecutar:\n{detail}"}  # fmt: skip
                await self.core.call("question", id=session, card=card)
                return
            listed = "\n".join(f"- {f['point']}\n{f.get('output') or ''}" for f in report["failed"])
            await self.core.call(
                "prompt", id=session, turnId=f"turn-check-{int(time.time() * 1000)}",
                content="Estos puntos del checklist no pasan. Corrígelos y, al terminar, acaba "
                f"con «Estado: listo».\n{listed}",
            )  # fmt: skip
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
                self._mark(project, task_id, index, "juez")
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
            text = "Tareas que vencen: " + "; ".join(found)
            await self._notify("task_due", found[0], text, refs[0] if len(refs) == 1 else None)
            await self.changed()
        return found

    async def _notify(self, kind: str, key: str, text: str, ref: str | None = None) -> None:
        if self.queue is not None:
            data = {"ref": f"task:{ref}"} if ref else None
            await self.queue.post(Entry("tasks", kind, key, text, data=data))

    # ── Voice tools ─────────────────────────────────────────────────────────

    async def _task_tool(self, raw_arguments: dict) -> str:
        p, action = dict(raw_arguments), raw_arguments.get("action")
        if action == "list":
            out = {"ok": True, **await self.rpc_list(p)}
        elif action == "show":
            out = await self.rpc_get(p)
        else:
            # Who speaks is the turns' word: validations and approvals only in the user's.
            # Eurus' tasks go to the card in use, whoever's turn it is; the app says its own.
            if action == "add" and not str(p.get("detail") or "").strip():
                return json.dumps({"ok": False, "code": "detail_required"})
            if p.get("action") == "add" and not p.get("project"):
                p = {**p, "project": self.active_card()}
            out = await self.act(p, by_user=self.user_ordering())
        return json.dumps(out, ensure_ascii=False)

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
        out["matches"] = exc.matches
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
