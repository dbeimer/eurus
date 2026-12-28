"""The task engine against a fake ACP host: every action, error code and event."""

import asyncio
import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from eurus.adapters.livekit.task_rpc import TaskEngine, users_turn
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

    async def call(self, op, timeout=30, **args):
        self.calls.append((op, args))
        await asyncio.sleep(0)
        if op == "list":
            return {"sessions": [dict(s) for s in self.sessions]}
        if op in self.answers:
            return self.answers[op]
        if op == "open":
            sid = f"acp-{len(self.sessions) + 1}"
            self.sessions.append({"session": sid, "kind": args.get("kind"), "busy": True,
                                  "task": args.get("task")})  # fmt: skip
            return {"session": sid, "cwd": args["cwd"], "isolated": args.get("isolate", False)}
        return {"ok": True}

    def of(self, op):
        return [a for name, a in self.calls if name == op]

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
    assert "tarjeta `plan`" in opened["message"] and str(folder) in opened["message"]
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


async def test_a_lost_session_is_replaced_from_the_summary_only(engine, host, root):
    ref = await add(engine, start=True)
    (root / "demo/tareas/arreglar-login/resumen.md").write_text("## Objetivo\nentrar")
    host.sessions.clear()
    await act(engine, "start", ref=ref)
    message = host.of("open")[-1]["message"]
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


async def test_models_by_level_and_a_rejected_one_is_told(engine, host):
    engine.options["models"]["high"] = "claude/opus"
    host.answers["open"] = {"session": "x", "modelError": "no"}
    out = await act(engine, "add", title="Difícil", level="high", start=True)
    assert out["ok"] and out["warnings"]
    assert (host.of("open")[0]["profile"], host.of("open")[0]["model"]) == ("claude", "opus")
    engine.queue.post.assert_awaited()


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
    assert (await engine.code_start({**ORDER, "task": ref}))["asked"]
    card = host.of("question")[-1]["card"]
    assert card["kind"] == "code" and card["handoff"]["objective"] == "login"
    assert [o["id"] for o in card["options"]] == ["accept", "reject", "later"]


async def propose(engine, host, ref, rid="q-1"):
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
    code = [a for a in host.of("open") if a["kind"] == "code"]
    assert len(code) == (1 if option == "accept" else 0)
    assert bool((await engine.rpc_get({"ref": ref}))["deferred"]) == (option == "later")
    if option == "later":
        assert (await act(engine, "program", ref=ref))["ok"]
        assert host.of("open")[-1]["kind"] == "code"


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


async def test_the_result_reaches_the_task_once_and_unvalidated_without_block(engine, host):
    ref = await add(engine, type="hacer", start=True)
    await engine.code_start({**ORDER, "task": ref, "user_ordered": True})
    notice = {"session": "acp-2", "turnId": "t9", "stopReason": "end_turn", "response": "ya"}
    for _ in range(2):
        engine.on_event({"ev": "notice", "notice": notice})
        await engine.idle()
    [sent] = host.of("prompt")
    assert sent["id"] == "acp-1" and "(sin validar)" in sent["content"]


async def test_review_by_parts_approves_once_everything_is_accepted(engine, host, root):
    ref = await add(engine, start=True)
    plan = root / "demo/tareas/arreglar-login/plan.md"
    plan.write_text("## Uno\na\n## Dos\nb\n")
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
    report = (await act(engine, "check", ref=ref))["checks"]
    assert report["passed"] == ["Pasa"]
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
    assert engine.queue.post.await_args.args[0].data == {"ref": f"task:{ref}"}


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
        if op == "open":
            raise RuntimeError("boom")
        return await working(op, timeout, **args)

    if how == "program":
        await answer(engine, "q-1", "later")
    host.call = broken
    if how == "accept":
        await answer(engine, "q-1", "accept")
        engine.queue.post.assert_awaited()
    else:
        assert (await act(engine, "program", ref=ref))["code"] == "failed"
    host.call = working
    assert (await act(engine, "program", ref=ref))["ok"]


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
    assert engine.queue.post.await_args.args[0].kind == "task_cover"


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
    assert await engine.gate("acp_create_session", {"task": ref, "message": "haz"}) is None
