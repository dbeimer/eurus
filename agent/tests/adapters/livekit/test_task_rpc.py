"""The task engine against a fake ACP host: every action, error code and event."""

import asyncio
import json
import signal
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from livekit.agents import ChatContext

from eurus.adapters.livekit.judging import run_commands
from eurus.adapters.livekit.task_rpc import TaskEngine, TaskNotices, users_turn, users_words
from eurus.agent.tool_search import NOTICE
from eurus.application.mailbox import Drop, Keep
from eurus.code_agents.host import confine
from eurus.config.settings import tasks_options

pytestmark = pytest.mark.asyncio


class Host:
    """`list`, `open`, `respond`… of the ACP host, in memory."""

    def __init__(self):
        self.sessions: list[dict] = []
        self.calls: list[tuple[str, dict]] = []
        self.listeners: list = []
        self.answers: dict[str, dict] = {}
        self.models: list[str] = []  # what the agent offers now; the first, the one in use

    def _options(self, session):
        listed = [{"modelId": m, "name": m.title()} for m in self.models]
        current = session.get("model") or (self.models or [None])[0]
        return {"models": {"availableModels": listed, "currentModelId": current}}

    async def call(self, op, timeout=30, **args):
        self.calls.append((op, args))
        await asyncio.sleep(0)
        if op == "list":
            return {"sessions": [dict(s) for s in self.sessions]}
        if op in self.answers:
            return self.answers[op]
        if op == "open":
            sid = f"acp-{len(self.sessions) + 1}"
            self.sessions.append({"session": sid, "kind": args.get("kind"),
                                  "busy": "message" in args, "task": args.get("task")})  # fmt: skip
            return {"session": sid, "cwd": args["cwd"], "isolated": args.get("isolate", False),
                    "init": self._options({})}  # fmt: skip
        session = next((s for s in self.sessions if s["session"] == args.get("id")), {})
        if op == "options":
            return {"options": self._options(session)}
        if op == "set_option":
            session["model"] = args["value"]
        if op in ("prompt", "to_code"):
            session["busy"] = True
        if op == "to_code":
            session.update(kind="code", question=None)
            return {"session": args["id"], "turnId": args["turnId"], "cwd": args["cwd"],
                    "isolated": False, "spent": {"seconds": 5, "tokens": {"input": 7}}}  # fmt: skip
        return {"ok": True}

    def of(self, op):
        """Its calls, but the first message of a task session: `first_message` has it."""
        return [a for name, a in self.calls
                if name == op and "turn-task" not in str(a.get("turnId"))]  # fmt: skip

    def rest(self):
        """Every turn is over."""
        for session in self.sessions:
            session["busy"] = False

    def get(self, sid):
        return next(s for s in self.sessions if s["session"] == sid)


@pytest.fixture
def host():
    return Host()


@pytest.fixture
def root(tmp_path):
    repo = tmp_path / "repo"
    (repo / "openspec").mkdir(parents=True)
    cards = repo / "memory" / "projects"
    (cards / "demo").mkdir(parents=True)
    (cards / "demo" / "PROJECT.md").write_text(
        f"---\nname: demo\ntipo: proyecto\nestado: activo\ndescription: d\nruta: {repo}\n---\n"
    )
    return cards


@pytest.fixture
def engine(root, host):
    queue = SimpleNamespace(post=AsyncMock())
    published = AsyncMock()
    built = TaskEngine(
        root, host, options=tasks_options({}), queue=queue, publish=published,
        user_ordering=lambda: True,
    )  # fmt: skip
    built.published = published
    return built


async def act(engine, action, **p):
    return await engine.act({"action": action, **p}, by_user=True)


def first_message(host) -> str:
    return next(a["content"] for op, a in reversed(host.calls)
                if op == "prompt" and "turn-task" in a["turnId"])  # fmt: skip


def write_documents(engine, ref, plan="## Uno\na\n"):
    folder = engine.files.folder(*ref.split("/"))
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "resumen.md").write_text("## Objetivo\nentrar\n")
    (folder / "plan.md").write_text(plan)
    return folder


async def add(engine, title="Arreglar login", **p):
    out = await act(engine, "add", title=title, project="demo", **p)
    assert out["ok"], out
    return out["task"]["ref"]


async def test_add_update_list_complete_reopen_and_their_errors(engine, host):
    ref = await add(engine, type="analizar", due="2026-01-01")
    listing = await engine.rpc_list({})
    assert listing["projects"] == ["general", "demo"]
    listed = listing["tasks"]
    assert listed[0]["ref"] == ref == "demo/arreglar-login" and listed[0]["overdue"]
    assert (await act(engine, "add", title="x", due="mañana"))["code"] == "invalid_value"
    assert (await act(engine, "update", ref=ref, title="Login Google"))["ok"]
    assert (await engine.rpc_get({"ref": "google"}))["ref"] == ref
    await add(engine, "Login Apple")
    ambiguous = await act(engine, "complete", ref="login")
    assert ambiguous["code"] == "ambiguous" and len(ambiguous["matches"]) == 2
    assert (await act(engine, "complete", ref="nada"))["code"] == "unknown_task"
    assert (await act(engine, "complete", ref=ref))["ok"]
    assert (await act(engine, "complete", ref=ref))["code"] == "already_done"
    assert (await engine.rpc_list({"done": True}))["tasks"][0]["done"]
    assert (await engine.rpc_get({"ref": ref}))["done"]
    assert (await act(engine, "reopen", ref=ref))["ok"]
    assert (await act(engine, "nope", ref=ref))["code"] == "invalid_value"
    assert json.loads(engine.published.await_args.args[0]["eurus.tasks"])["rev"] == engine.rev


def test_what_eurus_says_before_a_tool_keeps_the_users_turn():
    def said(*roles):
        return [SimpleNamespace(type="message", role=r) for r in roles]

    assert users_turn(said("assistant", "user", "assistant"))
    assert not users_turn(said("system", "assistant"))
    assert not users_turn([])


def test_the_users_words_are_the_last_ones_they_said():
    history = ChatContext.empty()
    assert users_words(history.items) == ""
    for role, text in (("user", "hola"), ("user", " anota esto "), ("assistant", "Anoto")):
        history.add_message(role=role, content=text)
    history.add_message(role="user", content="[aviso] terminó", extra={NOTICE: {"about": "x"}})
    assert users_words(history.items) == "anota esto"


@pytest.mark.parametrize("option", ["accept", "reject"])
async def test_closing_outside_the_users_turn_asks_with_a_card(engine, option):
    ref = await add(engine)
    engine.ask_user = AsyncMock(return_value=option)
    out = await engine.act({"action": "complete", "ref": ref}, by_user=False)
    assert out == {"ok": True, "asked": True}
    await engine.idle()
    assert bool((await engine.rpc_get({"ref": ref})).get("done")) is (option == "accept")


async def test_discard_closes_without_counting_as_done_and_reopens(engine):
    ref = await add(engine)
    out = await engine.act({"action": "discard", "ref": ref}, by_user=False)
    assert out["code"] == "needs_confirmation"
    task = (await act(engine, "discard", ref=ref))["task"]
    assert task["discarded"] and "done" not in task
    assert not (await engine.rpc_list({}))["tasks"]
    listed = (await engine.rpc_list({"done": True}))["tasks"][0]
    assert listed["discarded"] and "done" not in listed
    history = engine.files.done_file("demo").read_text()
    assert "- [ ] Arreglar login" in history and "descartada: " in history
    back = (await act(engine, "reopen", ref=ref))["task"]
    assert "discarded" not in back
    assert "descartada" not in engine.files.card("demo").read_text()


async def test_complete_asks_before_stopping_a_working_session(engine, host):
    ref = await add(engine, start=True)
    assert (await act(engine, "complete", ref=ref))["code"] == "busy"
    assert (await act(engine, "complete", ref=ref, stop=True))["ok"]
    assert host.of("cancel")


async def test_a_task_session_gets_its_brief_folder_and_protection(engine, host, root):
    ref = await add(engine, start=True, type="analizar")
    [opened] = host.of("open")
    repo = root.parent.parent
    folder = root / "demo" / "tareas" / "arreglar-login"
    assert opened["kind"] == "task" and opened["task"] == ref and opened["cwd"] == str(repo)
    assert opened["writable"] == [str(folder), str(repo / "openspec" / "changes")]
    assert opened["protected"] == [str(repo)]
    assert "tarjeta `review`" in first_message(host) and str(folder) in first_message(host)
    assert "## Siguiente paso" in (folder / "resumen.md").read_text()
    assert (await engine.rpc_get({"ref": ref}))["session"] == "acp-1"
    again = await act(engine, "start", ref=ref)
    assert again["existed"] and len(host.of("open")) == 1
    general = await act(engine, "add", title="Sin proyecto", start=True)
    assert general["ok"]
    place = host.of("open")[-1]
    assert place["cwd"].endswith("general/tareas/sin-proyecto") and place["protected"] == [
        str(repo)
    ]


async def test_a_new_session_gets_the_context_of_its_task_in_its_first_message(engine, host):
    ref = await add(engine, detail="Falla con Google {x}", files=["/tmp/log.txt"])
    folder = engine.files.folder(*ref.split("/"))
    (folder / "avance.md").write_text("probado con Gmail")
    await act(engine, "start", ref=ref)
    message = first_message(host)
    assert "Contexto de la tarea:\nFalla con Google {x}" in message
    files = message.split("Archivos de la tarea")[1]
    assert f"- {folder / 'avance.md'}" in files and "- /tmp/log.txt" in files
    assert "contexto.md" not in files and "resumen.md" not in files  # said already, and empty


async def test_a_very_long_context_goes_as_its_path(engine, host):
    ref = await add(engine, detail="x" * 9000, start=True)
    message = first_message(host)
    assert "x" * 9000 not in message
    assert f"- {engine.files.folder(*ref.split('/')) / 'contexto.md'}" in message


async def test_a_lost_session_is_replaced_from_the_summary_only(engine, host, root):
    ref = await add(engine, start=True)
    (root / "demo/tareas/arreglar-login/resumen.md").write_text("## Objetivo\nentrar")
    host.sessions.clear()
    await act(engine, "start", ref=ref)
    message = first_message(host)
    assert "Continúas" in message and "entrar" in message


async def test_the_limit_queues_and_starts_in_order_once(engine, host):
    refs = [await add(engine, f"Tarea {n}", start=True) for n in range(5)]
    assert len(host.of("open")) == 3
    assert (await engine.rpc_get({"ref": refs[3]}))["queued"]
    host.sessions[0]["question"] = {"card": {"kind": "choice"}}
    host.sessions[0]["busy"] = False  # paused ones do not count
    await asyncio.gather(engine.pump(), engine.pump())
    assert [a["task"] for a in host.of("open")][3:] == [refs[3]]
    engine.options["max_active"] = 0
    await engine.pump()
    assert len(host.of("open")) == 5


async def test_a_task_waits_for_the_model_the_user_wants_among_the_ones_offered(engine, host):
    host.models = ["grande", "rapido"]
    out = await act(engine, "add", title="Difícil", project="demo", level="high", start=True)
    assert out["needs_model"] and [m["id"] for m in out["models"]] == host.models
    ref = out["task"]["ref"]
    assert not host.sessions[0]["busy"] and (await engine.rpc_get({"ref": ref}))["needsModel"]
    gone = await act(engine, "start", ref=ref, model="retirado")
    assert gone["code"] == "model_unavailable" and gone["models"]
    out = await act(engine, "start", ref=ref, model="Rapido", proposed_model="grande",
                    model_reason="es difícil")  # fmt: skip
    assert out["existed"] and "needs_model" not in out and len(host.of("open")) == 1
    assert host.sessions[0]["model"] == "rapido" and "Ahora ofrece: grande" in first_message(host)
    stage = (await engine.rpc_get({"ref": ref}))["stages"]["analysis"]
    assert (stage["model"], stage["proposed"]) == ("rapido", "grande")
    assert stage["chosen_by"] == "usuario"
    assert (stage["level"], stage["reason"]) == ("high", "es difícil")


async def test_a_model_named_from_the_start_is_not_asked_and_a_missing_one_is_told(engine, host):
    host.models = ["grande", "rapido"]
    out = await act(engine, "add", title="Uno", start=True, model="rapido")
    assert "needs_model" not in out and host.sessions[0]["busy"]
    out = await act(engine, "add", title="Dos", start=True, model="retirado")
    assert out["needs_model"] and "retirado" in out["warnings"][0]
    engine.options["max_active"] = 1
    queued = await act(engine, "add", title="Tres", start=True)
    assert queued["queued"] and not engine.queue.post.await_count
    host.rest()
    await engine.pump()  # nobody is waiting for its answer now: a notice has Eurus propose one
    assert engine.queue.post.await_args.args[0].kind == "task_model"


async def test_the_proposal_marks_one_of_the_models_offered(engine, host):
    host.models = ["grande", "rapido"]
    engine._voice_llm = lambda: None
    engine._complete = AsyncMock(return_value='```{"model": "grande", "reason": "es largo"}```')
    ref = (await act(engine, "add", title="Uno", start=True))["task"]["ref"]
    await engine.idle()
    got = await engine.rpc_get({"ref": ref})
    assert (got["proposed"], got["reason"]) == ("grande", "es largo")


async def test_creating_the_session_of_a_task_twice_gives_the_same_one(engine, host):
    ref = await add(engine)
    first = await engine.gate("acp_create_session", {"task": ref, "message": "haz esto"})
    assert first["success"] and "haz esto" in first_message(host)
    again = await engine.gate("acp_create_session", {"task": ref, "message": "y esto"})
    assert again["existed"] and again["session"] == first["session"]
    assert "acp_send" in again["detail"]
    assert (await act(engine, "start", ref=ref))["session"] == first["session"]
    host.sessions.append({"session": "otra", "used": True})
    refused = await engine.gate("acp_send", {"task": ref, "session": "otra", "message": "x"})
    assert refused["error"] == "use_task_session" and refused["session"] == first["session"]
    assert len(host.of("open")) == 1


async def test_a_session_opened_apart_and_linked_is_the_one_of_its_task(engine, host):
    host.sessions.append({"session": "s1"})
    ref = await add(engine)
    await act(engine, "link", ref=ref, session="s1")
    assert (await act(engine, "start", ref=ref))["session"] == "s1" and not host.of("open")
    write_documents(engine, ref)
    await review(engine, host, ref, session="s1")
    await answer(engine, "q-r", "approve")
    assert [p["text"] for p in engine.points("demo", "arreglar-login")] == ["Va"]
    assert not host.of("to_code") and not host.of("open")  # it writes the code itself


# ── One approval ────────────────────────────────────────────────────────────


async def review(engine, host, ref, rid="q-r", session=None, **card):
    """The session shows the card that approves its plan and starts its code."""
    host.rest()
    sid = session or engine.resolve(ref)[1].meta["sesion"]
    card = {"kind": "review", "title": "Plan", "criteria": [{"text": "Va", "command": "true"}],
            "handoff": ORDER, "level": "medium", **card}  # fmt: skip
    question = {"id": rid, "session": sid, "kind": "question", "card": card, "turn": "turn-1"}
    host.get(sid)["question"] = question
    engine.on_event({"ev": "request", "request": question})
    await engine.idle()


async def analysed(engine, host, **p):
    host.models = ["grande", "rapido"]
    ref = await add(engine, type="analizar", start=True, model="grande", **p)
    write_documents(engine, ref)
    return ref


async def test_approving_starts_the_code_in_the_same_session_without_another_card(engine, host):
    ref = await analysed(engine, host)
    refused = await engine.code_start({**ORDER, "task": ref, "user_ordered": True})
    assert refused["code"] == "analysis_not_approved"
    await review(engine, host, ref, model="rapido", model_reason="solo edita")
    assert (await engine.code_start({**ORDER, "task": ref}))["code"] == "analysis_not_approved"
    engine.on_event({"ev": "resolved", "request": "q-r", "option": "approve", "by": "user"})
    host.get("acp-1")["question"] = None
    await engine.idle()
    [moved] = host.of("to_code")
    assert (moved["id"], moved["model"]) == ("acp-1", "rapido")
    folder = engine.files.folder(*ref.split("/"))
    assert f"{folder}/plan.md" in moved["message"] and "1. Va" in moved["message"]
    assert len(host.of("open")) == 1 and not host.of("question")
    got = await engine.rpc_get({"ref": ref})
    assert got["session"] == "acp-1" and got["codeSessions"] == [] and got["stage"] == "codigo"
    code, analysis = got["stages"]["code"], got["stages"]["analysis"]
    assert (code["model"], code["chosen_by"], code["level"]) == (
        "rapido", "propuesta aceptada", "medium"
    )  # fmt: skip
    assert analysis["result"] == "aprobado" and analysis["tokens"]["input"] == 7


async def test_the_model_changed_on_the_card_is_the_one_used(engine, host):
    ref = await analysed(engine, host)
    await review(engine, host, ref, model="rapido", model_reason="solo edita")
    host.get("acp-1")["question"] = None
    engine.on_event({"ev": "resolved", "request": "q-r", "option": "approve", "by": "user",
                     "model": "grande"})  # fmt: skip
    await engine.idle()
    assert host.of("to_code")[0]["model"] == "grande"
    code = engine.state(*ref.split("/"))["stages"]["code"]
    assert (code["proposed"], code["chosen_by"]) == ("rapido", "usuario")


async def test_eurus_alone_approves_nothing(engine, host):
    ref = await analysed(engine, host)
    await review(engine, host, ref)
    await answer(engine, "q-r", "approve", by="eurus")
    assert not host.of("to_code") and not engine.approved(*ref.split("/"))


async def test_a_plan_changed_after_it_was_shown_or_approved_is_asked_again(engine, host):
    ref = await analysed(engine, host)
    await review(engine, host, ref)
    write_documents(engine, ref, "Un párrafo antes de todo\n## Uno\na\n")
    assert (await act(engine, "approve_rest", ref=ref))["code"] == "stale_review"
    host.get("acp-1")["question"] = None
    await answer(engine, "q-r", "approve")
    assert not host.of("to_code") and "otra vez" in host.of("prompt")[-1]["content"]
    assert engine.queue.post.await_args.args[0].kind == "task_stale"
    await review(engine, host, ref, rid="q-2")
    host.get("acp-1")["question"] = None
    await answer(engine, "q-2", "later")
    write_documents(engine, ref, "## Uno\notra cosa\n")
    assert (await act(engine, "program", ref=ref))["code"] == "stale_review"
    host.rest()
    assert (await engine.code_start({**ORDER, "task": ref}))["code"] == "analysis_not_approved"


async def test_left_for_later_opens_nothing_until_it_is_asked_for(engine, host):
    ref = await analysed(engine, host)
    await review(engine, host, ref, model="rapido", model_reason="solo edita")
    host.get("acp-1")["question"] = None
    await answer(engine, "q-r", "later")
    got = await engine.rpc_get({"ref": ref})
    assert not host.of("to_code") and got["deferred"] and engine.approved(*ref.split("/"))
    assert got["codeModel"] == "rapido" and len(got["codeModels"]) == 2
    await propose(engine, host, ref)  # the agent insists: the user already said when
    assert "después" in host.of("dismiss")[-1]["message"] and not host.of("to_code")
    assert (await act(engine, "program", ref=ref, model="grande"))["ok"]
    await engine.idle()
    assert host.of("to_code")[0]["model"] == "grande"
    assert not (await engine.rpc_get({"ref": ref}))["deferred"]


@pytest.mark.parametrize("start", [False, True])
async def test_the_last_part_accepted_leaves_a_button_unless_the_user_said_go(engine, host, start):
    ref = await analysed(engine, host)
    await review(engine, host, ref)
    assert (await act(engine, "approve_rest", ref=ref, start=start))["ok"]
    [sent] = host.of("respond")
    assert sent["option"] == ("approve" if start else "later")
    host.get("acp-1")["question"] = None
    await answer(engine, "q-r", sent["option"])
    assert len(host.of("to_code")) == start
    assert bool((await engine.rpc_get({"ref": ref}))["deferred"]) is not start


async def test_an_approved_plan_starts_without_asking_and_only_if_nothing_was_added(engine, host):
    ref = await analysed(engine, host)
    await review(engine, host, ref, handoff=None)
    host.get("acp-1")["question"] = None
    await answer(engine, "q-r", "approve")
    engine.user_ordering = lambda: False
    offered = await engine.code_start({**ORDER, "task": ref})
    assert offered["code"] == "needs_model" and len(offered["models"]) == 2
    host.models = ["grande"]
    outside = {**ORDER, "context_file": "/otra/parte.md"}
    assert (await engine.code_start({**outside, "task": ref}))["asked"] and not host.of("to_code")
    await propose(engine, host, ref)  # the agent's own card, with nothing new
    assert host.of("to_code")[0]["request"] == "q-1" and "q-1" not in engine.asked


async def test_an_analysis_is_not_approved_without_its_plan_and_summary(engine, host):
    ref = await add(engine, type="analizar", start=True)
    await review(engine, host, ref)
    told = host.of("dismiss")[0]["message"]
    assert "resumen.md" in told and "plan.md" in told
    assert (await act(engine, "approve_rest", ref=ref))["code"] == "documents_missing"
    write_documents(engine, ref)
    await review(engine, host, ref, criteria=[])
    assert "criteria" in host.of("dismiss")[1]["message"]


async def test_each_stage_adds_what_its_turns_took(engine, host):
    ref = await analysed(engine, host)
    for turn in ("t1", "t1", "t2"):  # told twice counts once
        engine.on_event({"ev": "notice", "notice": {
            "session": "acp-1", "turnId": turn, "stopReason": "end_turn", "response": "ya",
            "spent": {"seconds": 2, "tokens": {"input": 3, "output": 1}}}})  # fmt: skip
        await engine.idle()
    stage = engine.state(*ref.split("/"))["stages"]["analysis"]
    assert stage["seconds"] == 4 and stage["tokens"] == {"input": 6, "output": 2}
    assert "code" not in engine.state(*ref.split("/"))["stages"]


async def test_its_own_result_is_not_sent_back_and_what_fails_stops_after_a_few(engine, host):
    ref = await analysed(engine, host)
    await review(engine, host, ref, criteria=[{"text": "Va", "command": "false"}])
    host.get("acp-1")["question"] = None
    await answer(engine, "q-r", "approve")
    engine.queue.post.reset_mock()
    for n in range(5):
        await end_turn(engine, host, f"t{n}", marks=[1])
    sent = host.of("prompt")
    assert len(sent) == 3 and all("no pasan" in p["content"] for p in sent)
    assert not any("Resultado de la sesión" in p["content"] for p in sent)
    assert "tras 3 intentos" in engine.queue.post.await_args.args[0].text
    assert engine.state(*ref.split("/"))["stages"]["code"]["result"] == "0/1 criterios"


async def test_no_sandbox_leaves_the_task_pending(engine, host):
    async def call(op, timeout=30, **args):
        if op == "open":
            raise RuntimeError("task_confine_unavailable")
        return {"sessions": []}

    host.call = call
    out = await act(engine, "add", title="X", start=True)
    assert out == {"ok": False, "code": "task_confine_unavailable"}
    assert "sesion" not in engine.resolve("x")[1].meta


ORDER = {"order": "hazlo", "objective": "login", "validation": "pytest"}


async def test_code_start_direct_asked_invalid_and_unapproved(engine, host):
    assert (await engine.code_start({"order": "x"}))["code"] == "invalid_handoff"
    assert (await engine.code_start(dict(ORDER)))["code"] == "needs_confirmation"
    engine.user_ordering = lambda: False
    assert (await engine.code_start({**ORDER, "user_ordered": True}))["code"] == "not_ordered"
    engine.user_ordering = lambda: True
    out = await engine.code_start({**ORDER, "user_ordered": True, "cwd": "/tmp"})
    opened = host.of("open")[-1]
    assert out["ok"] and opened["kind"] == "code" and opened["isolate"]
    assert "## Cómo se valida\npytest" in opened["message"]
    ref = await add(engine, type="analizar")
    assert (await engine.code_start({**ORDER, "task": ref}))["code"] == "analysis_not_approved"
    ref = await add(engine, "Otra", type="hacer", start=True)
    assert (await engine.code_start({**ORDER, "task": ref}))["code"] == "busy"
    host.rest()
    assert (await engine.code_start({**ORDER, "task": ref}))["asked"]
    card = host.of("question")[-1]["card"]
    assert card["kind"] == "code" and card["handoff"]["objective"] == "login"
    assert [o["id"] for o in card["options"]] == ["accept", "reject", "later"]


async def propose(engine, host, ref, rid="q-1"):
    host.rest()
    sid = engine.resolve(ref)[1].meta["sesion"]
    question = {"id": rid, "session": sid, "kind": "question",
                "card": {"kind": "code", "title": "c", "handoff": ORDER}}  # fmt: skip
    engine.on_event({"ev": "request", "request": question})
    await engine.idle()


async def answer(engine, rid, option, by="user"):
    engine.on_event({"ev": "resolved", "request": rid, "option": option, "by": by})
    await engine.idle()


@pytest.mark.parametrize("option", ["accept", "reject", "later"])
async def test_the_answer_to_a_proposal(engine, host, option):
    ref = await add(engine, type="hacer", start=True)
    await propose(engine, host, ref)
    await answer(engine, "q-1", option)
    await answer(engine, "q-1", option)
    assert len(host.of("to_code")) == (1 if option == "accept" else 0)
    assert len(host.of("open")) == 1
    assert bool((await engine.rpc_get({"ref": ref}))["deferred"]) == (option == "later")
    if option == "later":
        assert (await act(engine, "program", ref=ref))["ok"]
        await engine.idle()
        assert len(host.of("to_code")) == 1 == len(host.of("open"))


async def test_a_postponed_proposal_goes_stale_when_the_plan_changes(engine, host, root):
    ref = await add(engine, type="hacer", start=True)
    await propose(engine, host, ref)
    await answer(engine, "q-1", "later")
    (root / "demo/tareas/arreglar-login/plan.md").write_text("## Uno\nnuevo\n")
    assert (await act(engine, "program", ref=ref))["code"] == "stale_review"


async def test_code_without_an_approved_analysis_is_sent_back(engine, host):
    ref = await add(engine, type="analizar", start=True)
    await propose(engine, host, ref)
    assert (
        host.of("dismiss")[0]["request"] == "q-1"
        and "no está aprobado" in (host.of("dismiss")[0]["message"])
    )


async def test_the_result_of_an_earlier_separate_session_reaches_the_task_once(engine, host):
    ref = await add(engine, type="hacer", start=True)
    host.sessions.append({"session": "acp-2", "kind": "code", "task": ref})
    notice = {"session": "acp-2", "turnId": "t9", "stopReason": "end_turn", "response": "ya"}
    for _ in range(2):
        engine.on_event({"ev": "notice", "notice": notice})
        await engine.idle()
    [sent] = host.of("prompt")
    assert sent["id"] == "acp-1" and "(sin validar)" in sent["content"]


async def test_review_by_parts_approves_once_everything_is_accepted(engine, host, root):
    ref = await add(engine, start=True)
    plan = write_documents(engine, ref, "## Uno\na\n## Dos\nb\n") / "plan.md"
    host.sessions[0]["question"] = {"id": "q-r", "card": {"kind": "review"}}
    got = await engine.rpc_get({"ref": ref})
    assert [(r["part"], r["accepted"]) for r in got["review"]] == [("Uno", False), ("Dos", False)]
    assert got["stage"] == "revision"
    part = {"ref": ref, "file": "plan.md", "part": "Uno"}
    assert (await act(engine, "review_part", **{**part, "part": "Tres"}))["code"] == "unknown_part"
    assert (await act(engine, "review_part", digest="viejo", **part))["code"] == "stale_review"
    assert (await act(engine, "review_part", verdict="change", text="más corto", **part))["ok"]
    assert "más corto" in host.of("respond")[-1]["text"]
    assert (await act(engine, "review_part", **part))["ok"]
    assert not engine.approved("demo", "arreglar-login")
    assert (await act(engine, "approve_rest", ref=ref))["ok"]
    assert engine.approved("demo", "arreglar-login")
    assert host.of("respond")[-1]["option"] == "approve"
    host.sessions[0]["question"] = None
    assert (await engine.rpc_get({"ref": ref}))["stage"] == "cierre"
    plan.write_text("## Uno\na\n## Dos\nB\n")
    changed = (await engine.rpc_get({"ref": ref}))["review"]
    assert [r["accepted"] for r in changed] == [True, False]
    voice = await engine.act({"action": "approve_rest", "ref": ref}, by_user=False)
    assert voice["code"] == "invalid_value"


@pytest.mark.skipif(not confine.available(), reason="needs macOS sandbox-exec")
async def test_checks_run_only_accepted_commands_confined_while_analysing(engine, host, root):
    ref = await add(engine, start=True)
    repo = root.parent.parent
    listed = root / "demo/tareas/arreglar-login/checklist.md"
    listed.write_text(
        "- [ ] Pasa · comprobar: `true`\n- [ ] Escribe · comprobar: `echo x > a.py`\n"
        "- [ ] No existe · comprobar: `no-existe-xyz`\n- [ ] Cambiado · comprobar: `echo otro`\n"
        "- [ ] A mano · lo compruebas tú\n"
    )
    sid = engine.resolve(ref)[1].meta["sesion"]
    detail = "comprobar: `true`\ncomprobar: `echo x > a.py`\ncomprobar: `no-existe-xyz`"
    plan = {"id": "q-p", "session": sid, "kind": "question",
            "card": {"kind": "plan", "title": "p", "detail": detail}}  # fmt: skip
    engine.on_event({"ev": "request", "request": plan})
    await engine.idle()
    await answer(engine, "q-p", "go")
    assert "`true` · validado: comando" in listed.read_text()  # just accepted: they run now
    assert not host.of("prompt") and not host.of("question")
    report = (await act(engine, "check", ref=ref))["checks"]
    assert report["passed"] == []
    assert [f["point"] for f in report["failed"]] == ["Escribe", "No existe"]
    assert report["not_accepted"] == ["echo otro"] and report["yours"] == ["A mano"]
    assert not (repo / "a.py").exists()
    assert "validado: comando" in listed.read_text()
    assert (await act(engine, "check_point", ref=ref, index=4))["ok"]
    assert "validado: usuario" in listed.read_text()
    assert (await act(engine, "check_point", ref=ref, index=99))["code"] == "invalid_value"


async def test_the_judge_approves_nothing_when_it_fails_and_asks_at_the_third(engine, host, root):
    ref = await add(engine, start=True)
    listed = root / "demo/tareas/arreglar-login/checklist.md"
    listed.write_text("- [ ] Explica la causa\n")
    engine._voice_llm = lambda: "voz"
    engine._complete = AsyncMock(return_value="ilegible")
    assert (await act(engine, "check", ref=ref))["checks"]["judge_failed"]
    assert "validado" not in listed.read_text()
    reject = {"verdict": "continue", "reason": "falta", "criteria": [{"met": False}]}
    engine._complete = AsyncMock(return_value=json.dumps(reject))
    for _ in range(3):
        report = (await act(engine, "check", ref=ref))["checks"]
    assert report["failed"][0]["point"] == "Explica la causa"
    assert len(host.of("question")) == 1
    ok = {"verdict": "done", "reason": "ok", "criteria": [{"met": True}]}
    engine._complete = AsyncMock(return_value=json.dumps(ok))
    await act(engine, "check", ref=ref)
    assert "validado: juez" in listed.read_text()


async def test_due_tasks_are_announced_together_and_once_across_calls(engine, root, host):
    await add(engine, "Una", due="2026-12-23")
    ref = await add(engine, "Dos", due="2026-12-23 08:00")
    other = TaskEngine(root, host, options=tasks_options({}), queue=engine.queue)
    early = datetime(2026, 12, 23, 8, 30)
    assert len(await engine.announce_due(early)) == 1
    later = datetime(2026, 12, 23, 9, 0)
    both = await asyncio.gather(engine.announce_due(later), other.announce_due(later))
    assert sorted(map(len, both)) == [0, 1]
    await act(engine, "update", ref=ref, due="2026-12-24")
    assert len(await engine.announce_due(datetime(2026, 12, 24, 10))) == 1
    assert engine.queue.post.await_count == 3


async def test_the_tools_list_show_and_the_rpcs_register(engine):
    ref = await add(engine)
    tool = {t.id: t for t in engine.tools}
    assert set(tool) == {"task", "code_start"}
    listed = json.loads(await engine._task_tool({"action": "list"}))
    shown = json.loads(await engine._task_tool({"action": "show", "ref": ref}))
    assert listed["tasks"][0]["ref"] == shown["ref"] == ref
    bad = json.loads(await engine._code_tool({"order": "x"}))
    assert bad["code"] == "invalid_handoff"
    rpcs = {}
    engine.register(SimpleNamespace(register_rpc_method=rpcs.__setitem__))
    engine.close()
    assert set(rpcs) == {"taskList", "taskGet", "taskAction"}
    reply = await rpcs["taskGet"](SimpleNamespace(payload='{"ref": "nada"}'))
    assert json.loads(reply) == {"ok": False, "code": "unknown_task"}


async def test_a_hand_edit_of_a_card_is_published(engine, root, monkeypatch):
    monkeypatch.setattr("eurus.adapters.livekit.task_rpc.TICK", 0.01)
    engine.register()
    await asyncio.sleep(0.03)
    before = engine.rev
    card = root / "demo" / "PROJECT.md"
    card.write_text(card.read_text() + "## Tareas\n- A mano\n")
    await asyncio.sleep(0.05)
    engine.close()
    assert engine.rev > before


async def test_software_factory_from_a_task_never_works_in_the_original(
    engine, host, root, tmp_path
):
    from eurus.adapters.livekit.flow_rpc import FlowEngine

    repo, tree = root.parent.parent, tmp_path / "worktree"
    tree.mkdir()
    host.answers["open"] = {"session": "s2", "cwd": str(tree), "isolated": True}
    voice = SimpleNamespace(
        host="desk",
        _resolve=AsyncMock(return_value={"session": "s2", "cwd": str(tree)}),
        send=AsyncMock(return_value="sent"),
        _rpc=AsyncMock(), _enter=AsyncMock(), _flush=AsyncMock(),
        queue=SimpleNamespace(sources={}, post=AsyncMock()),
        runtime=SimpleNamespace(), outbox=SimpleNamespace(withdraw=AsyncMock()),
    )  # fmt: skip
    engine.flows = FlowEngine(voice=voice, available=lambda p: True)
    ref = await add(engine, type="hacer")
    out = await engine.code_start(
        {**ORDER, "task": ref, "flow": "software-factory", "user_ordered": True}
    )
    assert out["ok"], out
    await engine.idle()
    [opened] = host.of("open")
    assert opened["cwd"] == str(repo) and opened["isolate"] and "message" not in opened
    [run] = engine.flows.runs.values()
    assert run.stage == "build" and run.cwd == str(tree)
    session, message = voice.send.call_args.args
    assert session == "s2" and "## Cómo se valida" in message
    voice._rpc.assert_not_awaited()  # no second session for the first stage
    missing = await engine.code_start({**ORDER, "task": ref, "flow": "nope", "user_ordered": True})
    assert missing["code"] == "invalid_value"


async def test_one_due_task_points_its_notice_at_it(engine):
    ref = await add(engine, due="2026-12-23")
    await engine.announce_due(datetime(2026, 12, 23, 10))
    assert engine.queue.post.await_args.args[0].data["ref"] == f"task:{ref}"


async def test_eurus_cannot_complete_a_task_on_its_own(engine):
    ref = await add(engine)
    out = await engine.act({"action": "complete", "ref": ref}, by_user=False)
    assert out["code"] == "needs_confirmation" and not (await engine.rpc_get({"ref": ref})).get(
        "done"
    )


@pytest.mark.parametrize("option", ["accept", "reject", "later", None])
@pytest.mark.parametrize("with_task", [True, False])
async def test_the_card_shows_without_a_task_session(engine, host, option, with_task):
    engine.ask_user = AsyncMock(return_value=option)
    ref = await add(engine, type="hacer") if with_task else None
    repo = engine.files.root.parent.parent
    extra = {"task": ref} if with_task else {"cwd": str(repo)}
    assert (await engine.code_start({**ORDER, **extra}))["asked"]
    await engine.idle()
    question, options = engine.ask_user.await_args.args
    assert "Validación: pytest" in question and [o["id"] for o in options] == [
        "accept", "reject", "later"
    ]  # fmt: skip
    assert len(host.of("open")) == (1 if option == "accept" else 0)
    kept = [t for t in (await engine.rpc_list({}))["tasks"]]
    deferred = [t for t in kept if engine.state(*t["ref"].split("/")).get("deferred")]
    assert len(deferred) == (1 if option in ("later", None) else 0)
    if option == "later":
        assert (await act(engine, "program", ref=deferred[0]["ref"]))["ok"]
        assert host.of("open")[-1]["cwd"] == str(repo)


@pytest.mark.parametrize("how", ["accept", "program"])
async def test_a_proposal_survives_a_session_that_does_not_open(engine, host, how):
    ref = await add(engine, type="hacer", start=True)
    await propose(engine, host, ref)
    working = host.call

    async def broken(op, timeout=30, **args):
        if op == "to_code":
            raise RuntimeError("boom")
        return await working(op, timeout, **args)

    if how == "program":
        await answer(engine, "q-1", "later")
    host.call = broken
    if how == "accept":
        await answer(engine, "q-1", "accept")
        engine.queue.post.assert_awaited()
    else:
        assert (await act(engine, "program", ref=ref))["starting"]
        await engine.idle()
        engine.queue.post.assert_awaited()
    host.call = working
    assert (await act(engine, "program", ref=ref))["ok"]
    await engine.idle()
    assert len(host.of("to_code")) == 1


async def finished_stage(engine, session="acp-1", turn="t1"):
    notice = {"session": session, "turnId": turn, "stopReason": "end_turn",
              "response": "hecho\nEstado: listo"}  # fmt: skip
    engine.on_event({"ev": "notice", "notice": notice})
    await engine.idle()


def plan_with(engine, root, commands, *points):
    (root / "demo/tareas/arreglar-login/checklist.md").write_text("\n".join(points) + "\n")
    with engine.editing("demo", "arreglar-login") as state:
        state["commands"] = commands


@pytest.mark.skipif(not confine.available(), reason="needs macOS sandbox-exec")
async def test_a_failed_check_returns_to_the_agent_and_the_judge_waits(engine, host, root):
    await add(engine, start=True)
    plan_with(
        engine, root, ["echo roto; false"],
        "- [ ] Pasa · comprobar: `echo roto; false`", "- [ ] Explica la causa",
    )  # fmt: skip
    engine._complete = AsyncMock()
    await finished_stage(engine)
    [sent] = host.of("prompt")
    assert sent["id"] == "acp-1" and "roto" in sent["content"] and "Pasa" in sent["content"]
    engine._complete.assert_not_awaited()


@pytest.mark.skipif(not confine.available(), reason="needs macOS sandbox-exec")
async def test_a_command_that_does_not_exist_stops_the_task(engine, host, root):
    await add(engine, start=True)
    plan_with(engine, root, ["no-existe-xyz"], "- [ ] P · comprobar: `no-existe-xyz`")
    await finished_stage(engine)
    assert not host.of("prompt")
    assert "no-existe-xyz" in host.of("question")[0]["card"]["detail"]


async def test_the_judge_tells_the_agent_what_it_rejects(engine, host, root):
    await add(engine, start=True)
    plan_with(engine, root, [], "- [ ] Explica la causa")
    engine._voice_llm = lambda: "voz"
    reject = {"verdict": "continue", "reason": "sin causa", "criteria": [{"met": False}]}
    engine._complete = AsyncMock(return_value=json.dumps(reject))
    await finished_stage(engine)
    assert "sin causa" in host.of("prompt")[0]["content"]


async def test_a_changed_command_asks_the_user_to_accept_it(engine, host, root):
    await add(engine, start=True)
    plan_with(engine, root, ["true"], "- [ ] P · comprobar: `echo otro`")
    await finished_stage(engine)
    [sent] = host.of("question")
    assert sent["card"]["kind"] == "plan" and "comprobar: `echo otro`" in sent["card"]["detail"]
    assert not host.of("prompt")
    question = {"id": "q-1", "session": sent["id"], "kind": "question", "card": sent["card"]}
    engine.on_event({"ev": "request", "request": question})
    await engine.idle()
    await answer(engine, "q-1", "accept")
    assert engine.state("demo", "arreglar-login")["commands"] == ["echo otro"]


@pytest.mark.parametrize("users_turn", [True, False])
async def test_a_task_by_voice_goes_to_the_active_card(engine, users_turn):
    engine.active_card, engine.user_ordering = lambda: "demo", lambda: users_turn
    new = {"action": "add", "title": "Renovar el dominio", "detail": "Vence pronto"}
    assert json.loads(await engine._task_tool(new))["task"]["project"] == "demo"
    by_hand = await engine.rpc_action({**new, "title": "Otra"})
    assert by_hand["task"]["project"] == "general"


async def test_jotting_something_down_takes_one_call_and_keeps_the_users_words(engine):
    engine.active_card = lambda: "demo"
    engine.users_words = lambda: "anota renovar el dominio, que vence en enero"
    out = json.loads(await engine._task_tool({"action": "add", "title": "Renovar el dominio"}))
    assert out["ok"] and out["task"]["project"] == "demo"
    detail = (await engine.rpc_get({"ref": out["task"]["ref"]}))["detail"]
    assert detail == "El usuario dijo: «anota renovar el dominio, que vence en enero»"
    engine.user_ordering = lambda: False
    own = json.loads(await engine._task_tool({"action": "add", "title": "Otra cosa"}))
    assert own["code"] == "detail_required"


async def test_a_task_like_an_open_one_is_not_added_twice(engine):
    ref = await add(engine)
    again = {"action": "add", "title": "Arreglar el login", "project": "demo", "detail": "x"}
    refused = json.loads(await engine._task_tool(again))
    assert refused["code"] == "similar_task" and refused["matches"] == [f"{ref}: Arreglar login"]
    assert len((await engine.rpc_list({}))["tasks"]) == 1
    assert json.loads(await engine._task_tool({**again, "new": True}))["ok"]
    assert (await engine.rpc_action(again))["ok"]


async def test_the_list_says_which_card_is_in_use(engine):
    assert (await engine.rpc_list({}))["active"] is None
    engine.active_card = lambda: "demo"
    assert (await engine.rpc_list({}))["active"] == "demo"


async def test_project_work_needs_a_task_and_leaves_its_progress(engine, host, root):
    repo = str(root.parent.parent)
    host.sessions.append({"session": "s1", "cwd": repo, "isActive": True})
    refused = await engine.gate("acp_send", {"message": "haz"})
    assert refused["error"] == "task_required" and refused["project"] == "demo"
    assert await engine.gate("acp_send", {"message": "haz", "task": "none"}) is None
    assert await engine.gate("acp_send", {"message": "?", "waitForResponse": True}) is None
    ref = await add(engine)
    assert (await engine.gate("acp_send", {"message": "haz"}))["openTasks"] == [
        f"{ref}: Arreglar login"
    ]
    args = {"message": "haz", "task": ref}
    assert await engine.gate("acp_send", args) is None
    await engine.track("acp_send", args, {"success": True, "session": "s1"})
    assert await engine.gate("acp_send", {"message": "sigue"}) is None
    notice = {"session": "s1", "turnId": "t1", "response": "Login arreglado",
              "stopReason": "end_turn"}  # fmt: skip
    await engine._finished(notice)
    await engine._finished(notice)
    got = await engine.rpc_get({"ref": ref})
    assert got["codeSessions"] == ["s1"]
    assert (engine.files.folder("demo", "arreglar-login") / "avance.md").read_text().count(
        "Login arreglado"
    ) == 1
    engine.queue.post.assert_not_awaited()  # one notice per turn: the session's
    assert f"{ref}: Arreglar login" in await engine.cover("s1")


async def test_a_session_moves_between_tasks_when_linked(engine, host):
    host.sessions.append({"session": "s1"})
    first, second = await add(engine), await add(engine, "Otra")
    assert (await act(engine, "link", ref=first, session="s1"))["ok"]
    assert (await act(engine, "link", ref=second, session="s1"))["ok"]
    assert (await engine.rpc_get({"ref": first}))["codeSessions"] == []
    assert (await engine.rpc_get({"ref": second}))["codeSessions"] == ["s1"]
    assert (await act(engine, "link", ref=first, session="nope"))["code"] == "invalid_value"


async def test_context_goes_to_the_session_and_completing_ends_it(engine, host, root):
    host.sessions.append({"session": "s1", "sessionId": "c1", "isActive": True})
    ref = await add(engine, detail="Falla con Google", files=["/tmp/log.txt"])
    got = await engine.rpc_get({"ref": ref})
    assert got["detail"] == "Falla con Google" and got["contextFiles"] == ["/tmp/log.txt"]
    args = {"message": "haz", "task": ref}
    assert await engine.gate("acp_send", args) is None
    assert args["files"][0].endswith("contexto.md") and args["files"][1] == "/tmp/log.txt"
    await engine.track("acp_send", args, {"success": True, "session": "s1"})
    assert (await act(engine, "complete", ref=ref))["ok"]
    assert host.of("end") == [{"id": "s1"}]
    assert (await engine.rpc_get({"ref": ref}))["history"][0]["conversation"] == "c1"
    refused = json.loads(await engine._task_tool({"action": "add", "title": "x"}))
    assert refused["code"] == "detail_required"


async def test_a_flow_needs_a_task_and_shows_in_it(engine):
    ref = await add(engine)
    runs = {}
    flows = SimpleNamespace(
        runs=runs, _brief=lambda run: {"sessions": [run.session]},
        cancel=AsyncMock(),
    )  # fmt: skip
    engine.flows = flows
    assert engine.require_for_flow(None)["error"] == "task_required"
    assert engine.require_for_flow("nada")["error"] == "unknown_task"
    assert engine.require_for_flow(ref) is None
    runs["r1"] = SimpleNamespace(id="r1", status="running", session="f1")
    engine.attach_run_to(ref, "r1")
    assert (await engine.rpc_get({"ref": ref}))["runs"] == ["r1"]
    assert engine.linked_task("f1")[1].id == "arreglar-login"
    assert (await act(engine, "complete", ref=ref))["ok"]
    flows.cancel.assert_awaited_once_with("r1")


async def test_a_new_task_prefers_a_new_session(engine, host):
    host.sessions.append({"session": "old", "used": True, "isActive": True})
    ref = await add(engine)
    args = {"message": "haz", "task": ref, "session": "old"}
    assert (await engine.gate("acp_send", args))["error"] == "new_session_preferred"
    assert await engine.gate("acp_send", {**args, "reuse": True}) is None


async def test_checks_inherit_neither_the_env_file_nor_the_ignored_signals(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("EURUS_PRUEBA=del-archivo\n")
    monkeypatch.setattr("eurus.config.settings.PROJECT_DIR", tmp_path)
    monkeypatch.setenv("EURUS_PRUEBA", "secreta")
    monkeypatch.setenv("OTRA_PRUEBA", "visible")
    before = signal.signal(signal.SIGTERM, signal.SIG_IGN)
    try:
        commands = ['echo "[$EURUS_PRUEBA][$OTRA_PRUEBA]"', "kill -TERM $$; echo vivo"]
        results = [(code, out) async for _, code, out in run_commands(commands, None, 10)]
        assert signal.getsignal(signal.SIGTERM) is signal.SIG_IGN  # Eurus's own, untouched
    finally:
        signal.signal(signal.SIGTERM, before)
    assert results == [(0, "[][visible]\n"), (-signal.SIGTERM, "")]


# ── Acceptance criteria ─────────────────────────────────────────────────────

CRITERIA = [
    {"text": "Existe a", "command": "test -f a"},
    {"text": "Existe b", "command": "test -f b"},
    {"text": "Se ve bien", "by_user": True},
]
BLOCK = '```eurus-result\n{"changed": "login", "validated": "pytest"}\n```'


async def accept_plan(engine, ref, criteria=CRITERIA, rid="q-plan", option="go"):
    engine.core.rest()
    sid = engine.resolve(ref)[1].meta["sesion"]
    card = {"kind": "plan", "title": "Plan", "criteria": criteria}
    question = {"id": rid, "session": sid, "kind": "question", "card": card}
    engine.on_event({"ev": "request", "request": question})
    await engine.idle()
    await answer(engine, rid, option)


async def coding(engine, host, tmp_path, criteria=CRITERIA):
    """A task with its criteria agreed and its coding session at work in a folder of its own."""
    tree = tmp_path / "worktree"
    tree.mkdir()
    ref = await add(engine, type="hacer", start=True)
    await accept_plan(engine, ref, criteria)
    await engine.code_start({**ORDER, "task": ref, "user_ordered": True})
    await engine.idle()
    host.get("acp-1")["cwd"] = str(tree)
    host.calls.clear()
    return ref, tree


async def mark(engine, ref, number, key="t#1"):
    engine.on_event({"ev": "criterion", "session": "acp-1", "task": ref, "number": number,
                     "turnId": "t1", "key": key})  # fmt: skip
    await engine.idle()


async def end_turn(engine, host, turn="t1", response=BLOCK, busy=False, **extra):
    host.get("acp-1")["busy"] = busy
    notice = {"session": "acp-1", "turnId": turn, "stopReason": "end_turn",
              "response": response, **extra}  # fmt: skip
    engine.on_event({"ev": "notice", "notice": notice})
    await engine.idle()


async def states(engine, ref):
    return [p["state"] for p in (await engine.rpc_get({"ref": ref}))["checklist"]]


async def test_live_checklist_moves_with_each_mark_and_only_commands_validate(
    engine, host, tmp_path
):
    ref, tree = await coding(engine, host, tmp_path)
    (tree / "a").touch()
    await mark(engine, ref, 1, "t#1")
    assert await states(engine, ref) == ["validated", "open", "open"]
    before = engine.rev
    await mark(engine, ref, 2, "t#2")  # its command fails: still working, no reproach
    assert await states(engine, ref) == ["validated", "claimed", "open"] and engine.rev > before
    await mark(engine, ref, 3, "t#3")  # the user's
    await mark(engine, ref, 9, "t#4")
    assert await states(engine, ref) == ["validated", "claimed", "open"]
    assert not host.of("prompt") and not host.of("question")
    [listed] = (await engine.rpc_list({}))["tasks"]
    assert listed["criteria"] == {"validated": 1, "total": 3}


async def test_live_checklist_every_turn_runs_all_again_and_returns_what_fails(
    engine, host, tmp_path
):
    ref, tree = await coding(engine, host, tmp_path)
    (tree / "a").touch()
    await mark(engine, ref, 1)
    (tree / "a").unlink()  # broken later in the same turn
    (tree / "b").touch()
    engine._complete = AsyncMock()
    await end_turn(engine, host, marks=[1, 2])
    assert await states(engine, ref) == ["open", "validated", "open"]
    [sent] = host.of("prompt")
    assert sent["id"] == "acp-1" and "Cambió: login" not in sent["content"]
    assert "no pasan" in sent["content"] and "Existe a" in sent["content"]
    assert "Existe b" not in sent["content"]
    engine._complete.assert_not_awaited()


async def test_live_checklist_unmarked_criteria_go_back_once_then_the_user_is_told(
    engine, host, tmp_path
):
    ref, tree = await coding(engine, host, tmp_path)
    (tree / "a").touch()
    await end_turn(engine, host)
    [sent] = host.of("prompt")  # nobody marked b, and it is not done: back to the coding session
    assert sent["id"] == "acp-1" and "2. Existe b" in sent["content"]
    assert "Existe a" not in sent["content"] and "Se ve bien" not in sent["content"]
    assert await states(engine, ref) == ["validated", "open", "open"]
    engine.queue.post.reset_mock()
    await end_turn(engine, host, "t2", "No se puede sin la clave")
    assert "no pasan" in host.of("prompt")[-1]["content"] and len(host.of("prompt")) == 2
    told = [c.args[0] for c in engine.queue.post.await_args_list]
    assert any(e.kind == "task_criteria" and "Existe b" in e.text for e in told)


async def test_live_checklist_a_result_cut_with_its_process_is_resumed(
    engine, host, root, tmp_path
):
    ref, tree = await coding(engine, host, tmp_path)
    host.sessions.append({"session": "acp-2", "kind": "code", "task": ref})
    with engine.editing(*ref.split("/")) as state:
        state["unsent"] = {"t1": {"session": "acp-2", "response": BLOCK, "pid": None}}
        state["returned"] = {"acp-2": "-"}
    other = TaskEngine(root, host, options=tasks_options({}), queue=engine.queue)
    await other._resume_results()
    await other._resume_results()
    assert [p["id"] for p in host.of("prompt")] == ["acp-1"]


async def test_live_checklist_the_handoff_numbers_only_what_the_agent_marks(engine, host, tmp_path):
    ref = await add(engine, type="hacer", start=True)
    await accept_plan(engine, ref, [CRITERIA[2], *CRITERIA[:2]])
    await engine.code_start({**ORDER, "task": ref, "user_ordered": True})
    await engine.idle()
    message = host.of("to_code")[-1]["message"]
    assert "2. Existe a (se comprueba con `test -f a`)\n3. Existe b" in message
    assert "`Criterio N: hecho`" in message and "Se ve bien" not in message


async def test_agreed_criteria_become_the_checklist_and_keep_what_was_validated(engine, host, root):
    ref = await add(engine, type="analizar", start=True)
    listed = root / "demo/tareas/arreglar-login/checklist.md"
    await accept_plan(engine, ref, option="change")
    assert not listed.exists()
    await accept_plan(engine, ref, rid="q-2")
    assert listed.read_text() == (
        "- [ ] Existe a · comprobar: `test -f a`\n- [ ] Existe b · comprobar: `test -f b`\n"
        "- [ ] Se ve bien · lo compruebas tú\n"
    )
    assert engine.state("demo", "arreglar-login")["commands"] == ["test -f a", "test -f b"]
    assert not host.of("prompt")  # what is not done yet is nobody's failure
    await act(engine, "check_point", ref=ref, index=2)
    await accept_plan(engine, ref, [CRITERIA[2], {"text": "Va", "command": "true"}], "q-3")
    assert listed.read_text() == (
        "- [x] Se ve bien · lo compruebas tú · validado: usuario\n"
        "- [x] Va · comprobar: `true` · validado: comando\n"
    )
    await accept_plan(engine, ref, [], "q-4")  # a plan of steps takes nothing back
    assert engine.state("demo", "arreglar-login")["commands"] == ["true"]


async def test_agreed_criteria_are_required_before_proposing_code(engine, host):
    ref = await add(engine, type="analizar", start=True)
    write_documents(engine, ref)
    assert (await act(engine, "approve_rest", ref=ref))["ok"]
    await propose(engine, host, ref)
    assert "criterios" in host.of("dismiss")[0]["message"]
    assert not engine.state("demo", "arreglar-login").get("proposal")
    assert (await engine.code_start({**ORDER, "task": ref}))["code"] == "criteria_not_agreed"
    await accept_plan(engine, ref)
    await propose(engine, host, ref, "q-9")
    assert len(host.of("dismiss")) == 1 == len(host.of("to_code"))


async def test_a_code_proposal_opens_in_its_own_folder(engine, host, tmp_path):
    out = await act(engine, "add", title="Sin ruta", type="hacer", start=True)
    ref = out["task"]["ref"]
    sid = engine.resolve(ref)[1].meta["sesion"]
    card = {"kind": "code", "title": "c", "handoff": ORDER, "cwd": str(tmp_path)}
    question = {"id": "q-1", "session": sid, "kind": "question", "card": card}
    engine.on_event({"ev": "request", "request": question})
    await engine.idle()
    host.rest()
    await answer(engine, "q-1", "accept")
    assert host.of("to_code")[-1]["cwd"] == str(tmp_path)


@pytest.mark.parametrize("option", ["accept", "reject"])
async def test_close_card_comes_once_and_completes_only_on_a_yes(engine, host, tmp_path, option):
    engine.ask_user = AsyncMock(return_value=option)
    ref, tree = await coding(engine, host, tmp_path)
    for name in "ab":
        (tree / name).touch()
    await end_turn(engine, host, marks=[1, 2])
    [call] = engine.ask_user.await_args_list
    question, options = call.args
    assert "2 de 3" in question and "- Se ve bien" in question
    assert [o["label"] for o in options] == ["Completar la tarea", "Todavía no"]
    got = await engine.rpc_get({"ref": ref})
    assert bool(got.get("done")) is (option == "accept")
    assert got["checklist"][2]["state"] == "open"  # completing validates nothing of the user's
    if option == "reject":
        await end_turn(engine, host, "t2", marks=[1])
        assert engine.ask_user.await_count == 1  # nothing changed
        (tree / "a").unlink()
        await end_turn(engine, host, "t3")
        (tree / "a").touch()
        await end_turn(engine, host, "t4", marks=[1])
        assert engine.ask_user.await_count == 2


async def test_close_card_waits_for_a_whole_check_in_green(engine, host, tmp_path):
    engine.ask_user = AsyncMock(return_value="reject")
    ref, tree = await coding(engine, host, tmp_path)
    (tree / "a").touch()
    await end_turn(engine, host, marks=[1, 2])
    engine.ask_user.assert_not_awaited()  # b fails
    host.rest()
    (tree / "b").touch()
    (tree / "a").unlink()  # validated before, broken since: only the final check can tell
    await act(engine, "check", ref=ref)
    await engine.idle()
    engine.ask_user.assert_not_awaited()
    assert await states(engine, ref) == ["open", "validated", "open"]
    assert "Existe a" in host.of("prompt")[-1]["content"]
    (tree / "a").touch()
    host.get("acp-1")["busy"] = True
    await act(engine, "check", ref=ref)
    await engine.idle()
    engine.ask_user.assert_not_awaited()  # code at work
    host.get("acp-1")["busy"] = False
    await act(engine, "check", ref=ref)
    await engine.idle()
    engine.ask_user.assert_awaited_once()


async def test_close_card_nobody_answered_may_come_back_and_never_cuts_code(engine, host, tmp_path):
    ref, tree = await coding(engine, host, tmp_path)
    for name in "ab":
        (tree / name).touch()
    engine.ask_user = AsyncMock(side_effect=RuntimeError("se fue"))
    await end_turn(engine, host, marks=[1, 2])

    async def later(question, options):
        host.get("acp-1")["busy"] = True  # new code while the card waited
        return "accept"

    engine.ask_user = later
    await end_turn(engine, host, "t2", marks=[])
    assert not (await engine.rpc_get({"ref": ref})).get("done") and not host.of("cancel")


async def test_close_card_does_not_come_out_before_any_work(engine, host):
    engine.ask_user = AsyncMock()
    ref = await add(engine, type="analizar", start=True)
    await accept_plan(engine, ref, [{"text": "Va", "command": "true"}])
    engine.ask_user.assert_not_awaited()


async def test_voice_list_complete_by_project_and_without_empty_fields(engine):
    titles = [f"Tarea número {n} " + "con un título muy largo " * 20 for n in range(30)]
    for title in titles:
        await add(engine, title)
    assert (await act(engine, "add", title="Comprar pan", project="general"))["ok"]

    async def ask(**p):
        return json.loads(await engine._task_tool({"action": "list", **p}))

    everything = await ask()
    assert everything["total"] == 31 == len(everything["tasks"])
    mine = await ask(project="Demo")
    assert (mine["project"], mine["total"]) == ("demo", 30)
    assert [t["title"] for t in mine["tasks"]] == [t.strip() for t in titles]
    for task in mine["tasks"]:
        assert not [v for v in task.values() if v is None or v is False or v in ("", [], {})]
    assert (await ask(query="nada de esto"))["total"] == 0
    wrong = await ask(project="otro")
    assert wrong == {"ok": False, "code": "unknown_project", "projects": ["general", "demo"]}
    # The windows get what they always got.
    raw = await engine.rpc_list({"project": "demo"})
    assert len(raw["tasks"]) == 31 and set(raw) == {"tasks", "projects", "active"}
    assert raw["tasks"][0]["due"] is None and raw["tasks"][0]["overdue"] is False


def failed_start(engine):
    return next(
        c.args[0] for c in engine.queue.post.await_args_list if c.args[0].kind == "task_code"
    )


async def test_a_stale_task_notice_is_not_said(engine, host):
    """«The code did not start» until a session of its task opens, or the task is closed."""
    ref = await add(engine, type="hacer", start=True)
    host.sessions[0]["task"] = ref  # its analysis does not count
    host.sessions.append({"session": "old", "kind": "code", "task": ref})  # nor an earlier one
    engine.open_code = AsyncMock(return_value={"ok": False, "code": "failed"})
    await propose(engine, host, ref)
    await answer(engine, "q-1", "accept")
    entry, notices = failed_start(engine), TaskNotices(None, engine)
    assert isinstance(await notices.check(entry), Keep)
    host.sessions.append({"session": "by-hand", "kind": "code", "task": ref})
    assert isinstance(await notices.check(entry), Drop)
    host.sessions.pop()
    await act(engine, "complete", ref=ref, stop=True)
    assert isinstance(await notices.check(entry), Drop)


async def test_a_stale_task_notice_of_due_dates_leaves_out_the_closed_ones(engine):
    one, two = [await add(engine, t, due="2026-01-01") for t in ("Uno", "Dos")]
    await engine.announce_due(datetime(2026, 6, 1))
    entry, notices = engine.queue.post.await_args.args[0], TaskNotices(None, engine)
    assert "Uno" in notices.body(entry) and "Dos" in notices.body(entry)
    await act(engine, "complete", ref=one)
    assert isinstance(await notices.check(entry), Keep)
    assert "Uno" not in notices.body(entry) and "Dos" in notices.body(entry)
    await act(engine, "complete", ref=two)
    assert isinstance(await notices.check(entry), Drop)


@pytest.mark.parametrize("kind", ["review", "analysis"])
async def test_approving_every_part_answers_the_card_that_asks_it(engine, host, root, kind):
    ref = await add(engine, type="analizar", start=True)
    write_documents(engine, ref)
    host.sessions[0]["question"] = {"id": "q-9", "card": {"kind": kind}}
    assert (await act(engine, "approve_rest", ref=ref))["ok"]
    assert [a["request"] for a in host.of("respond")] == ["q-9"]


@pytest.mark.asyncio
async def test_live_lines_are_a_fraction_of_the_list(engine):
    for n in range(5):
        await add(engine, f"Tarea número {n}")
    lines = engine.live([])
    assert lines[:2] == ["demo/tarea-numero-0", "demo/tarea-numero-1"] and len(lines) == 5
    assert len("\n".join(lines)) * 4 < len(await engine._task_tool({"action": "list"}))
