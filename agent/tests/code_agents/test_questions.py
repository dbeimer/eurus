"""The host's pause: nothing but one answer reaches a session that asked."""

import asyncio
import json

import pytest

from eurus.application import questions as cards
from eurus.code_agents.host import acp, server
from eurus.code_agents.host import questions as Q
from eurus.code_agents.host import sessions as S
from eurus.code_agents.host.core import Client, Core, saved

pytestmark = pytest.mark.asyncio

BODY = '{"kind": "%s", "title": "¿Cómo?", "options": [{"id": "a", "label": "A"}]}'
CARD = f"```eurus-card\n{BODY}\n```"


class Writer:
    def __init__(self):
        self.lines: list[dict] = []

    def is_closing(self):
        return False

    def write(self, data: bytes):
        self.lines.append(json.loads(data))


class Agent:
    """A fake connection: each prompt turn ends with the next reply."""

    def __init__(self):
        self.prompts: list[str] = []
        self.notified: list[str] = []
        self.replies: list[str] = []
        self.sid = "s"

    async def request(self, method, params):
        self.prompts.append(params["prompt"][-1]["text"])
        text = self.replies.pop(0) if self.replies else "listo"
        chunk = {"sessionUpdate": "agent_message_chunk",
                 "content": {"type": "text", "text": text}}  # fmt: skip
        S.on_update(self.sid, 0, chunk)
        return {"stopReason": "end_turn"}

    def notify(self, method, params):
        self.notified.append(method)

    def kill(self):
        pass


@pytest.fixture
def core(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    c = Core()
    c.persisting = False
    for module in (S, Q, server):
        monkeypatch.setattr(module, "CORE", c)
    return c


def session(core, kind="choice") -> Agent:
    agent = Agent()
    agent.replies.append("Miré las dos.\n" + CARD % kind)
    core.sessions["s"] = S.Session(id="s", conn=agent, session_id="conv", instructed=True)
    core.order.append("s")
    return agent


def client(core, cid: int, questions: bool) -> Writer:
    writer = Writer()
    core.clients[cid] = Client(writer, questions=questions)
    return writer


async def run(turn="turn-1", text="haz"):
    out = await S.prompt("s", text, turn, None, None)
    await asyncio.sleep(0.01)
    return out


async def test_the_session_pauses_and_takes_only_one_answer(core):
    new, old = client(core, 1, True), client(core, 2, False)
    agent = session(core)
    await run()
    question = core.sessions["s"].question
    assert question["card"]["title"] == "¿Cómo?" and not question["userOnly"]
    assert S.list_sessions()[0]["state"] == "waiting_answer"
    assert core.notices[0][0]["response"] == "Miré las dos."
    assert [m for m in new.lines if m["ev"] == "request"]
    assert not [m for m in old.lines if m["ev"] == "request"]
    assert server._requests(1) == [question] and server._requests(2) == []
    refused = await run(text="otra orden")
    assert refused["error"] == "waiting_answer" and len(agent.prompts) == 1
    S.cancel("s")
    assert core.sessions["s"].question == question
    answers = await asyncio.gather(
        Q.respond(question["id"], {"option": "a", "text": "esa"}, S.prompt),
        Q.respond(question["id"], {"option": "a"}, S.prompt),
    )
    await asyncio.sleep(0.01)
    assert [a.get("error") for a in answers] == [None, "already_answered"]
    assert len(agent.prompts) == 2 and "A (`a`)" in agent.prompts[1]
    assert core.sessions["s"].question is None


async def test_every_voice_turn_carries_its_rules_and_typed_ones_do_not(core):
    agent = session(core)
    agent.replies, sent, request = [], [], agent.request

    async def spy(method, params):
        sent.append([b["text"] for b in params["prompt"]])
        return await request(method, params)

    agent.request = spy
    await run()
    core.sessions["s"].viewers.add((1, "voice"))  # the bridge: Eurus reads it as it is written
    await run("turn-2")
    await run("direct-1")
    assert sent == [[acp.VOICE_REPORT, "haz"], [acp.VOICE_LIVE, "haz"], ["haz"]]
    assert all(r.startswith(acp.EURUS_VOICE_TAG) for r in (acp.VOICE_REPORT, acp.VOICE_LIVE))


async def test_typing_in_the_session_answers_it(core):
    agent = session(core)
    await run()
    out = await run("direct-9", "la A")
    assert not out.get("error") and agent.prompts[-1] == "la A"
    assert core.sessions["s"].question is None


@pytest.mark.parametrize("kind", ["plan", "review", "analysis", "code"])
async def test_eurus_cannot_approve(core, kind):
    session(core, kind)
    await run()
    rid = core.sessions["s"].question["id"]
    refused = await Q.respond(rid, {"option": "a", "by": "eurus"}, S.prompt)
    assert refused == {"ok": False, "error": "user_only"}
    assert core.sessions["s"].question


async def test_an_answer_that_cannot_be_sent_leaves_it_open(core):
    session(core)
    await run()
    s = core.sessions["s"]
    s.conn = None  # its agent is gone and does not come back
    out = await Q.respond(s.question["id"], {"option": "a"}, S.prompt)
    assert out == {"ok": False, "error": "Not connected"} and s.question and not s.held


@pytest.mark.parametrize("why", ["busy", "starting", "external"])
async def test_a_held_answer_is_delivered_once_when_the_session_is_free(core, why):
    watcher = client(core, 1, True)
    agent = session(core)
    await run()
    s = core.sessions["s"]
    rid = s.question["id"]
    setattr(s, why, True)
    out = await Q.respond(rid, {"option": "a", "text": "esa"}, S.prompt)
    assert out == {"ok": True, "session": "s", "queued": True} and s.question is None
    again = await Q.respond(rid, {"option": "a"}, S.prompt)
    assert again["error"] == "already_answered"
    assert [m["option"] for m in watcher.lines if m["ev"] == "resolved"] == ["a"]
    assert len(agent.prompts) == 1 and saved(s)["held"]
    setattr(s, why, False)
    if why == "busy":
        S.turn_ended("s", 0, "turn-0", {"stopReason": "end_turn"}, None)
    else:
        S._deliver_held("s")
    await asyncio.sleep(0.01)
    S._deliver_held("s")
    await asyncio.sleep(0.01)
    assert len(agent.prompts) == 2 and "A (`a`)" in agent.prompts[1] and "esa" in agent.prompts[1]
    assert s.held == []


async def test_a_held_answer_travels_with_the_next_one_if_the_agent_asks_again(core):
    agent = session(core)
    await run()
    s = core.sessions["s"]
    s.busy, s.turn = True, ["turn-0", CARD % "choice"]
    await Q.respond(s.question["id"], {"text": "primera"}, S.prompt)
    S.turn_ended("s", 0, "turn-0", {"stopReason": "end_turn"}, None)
    await asyncio.sleep(0.01)
    assert s.question and len(agent.prompts) == 1  # paused: the new card needs its answer
    await Q.respond(s.question["id"], {"text": "segunda"}, S.prompt)
    await asyncio.sleep(0.01)
    assert len(agent.prompts) == 2 and s.held == []
    assert "primera" in s.last_task and "segunda" in agent.prompts[1]


async def test_a_held_answer_survives_a_restart(core, monkeypatch):
    session(core)
    await run()
    s = core.sessions["s"]
    s.busy = True
    await Q.respond(s.question["id"], {"text": "sí, la A"}, S.prompt)
    o = S.restore_opts(json.loads(json.dumps(saved(s))))
    agent = Agent()

    async def start(sid, gen, o, profile, base):
        x = core.sessions[sid]
        x.conn, x.session_id, x.starting, x.instructed = agent, "conv", False, True
        x.gen = 0
        return {"session": sid}

    monkeypatch.setattr(S, "start", start)
    monkeypatch.setattr(S, "resolve_profile", lambda p: {"id": "x"})
    core.sessions.clear()
    core.order.clear()
    await S.open_session(o)
    await asyncio.sleep(0.01)
    assert len(agent.prompts) == 1 and "sí, la A" in agent.prompts[0]
    assert core.sessions["s"].held == []


async def test_marks_of_criteria_are_told_live_and_only_in_coding_sessions(core):
    watcher = client(core, 1, True)
    agent = session(core)
    s = core.sessions["s"]
    s.kind, s.task = "code", "demo/x"

    def write(text):
        content = {"type": "text", "text": text}
        S.on_update("s", 0, {"sessionUpdate": "agent_message_chunk", "content": content})

    def told():
        return [m["number"] for m in watcher.lines if m["ev"] == "criterion"]

    s.turn, s.busy = ["turn-1", ""], True
    write("Listo.\nCrite")
    write("rio 1: hecho")
    assert told() == []
    write("\nEl criterio 2: hecho a medias\n")
    assert told() == [1]
    write("**Criterio 3: hecho.**")
    S.on_update("s", 0, {"sessionUpdate": "tool_call", "toolCallId": "t"})
    assert told() == [1, 3]
    write("Fin.\nCriterio 4: hecho")
    S.turn_ended("s", 0, "turn-1", {"stopReason": "end_turn"}, None)
    assert told() == [1, 3, 4]
    notice = core.notices[-1][0]
    assert notice["marks"] == [1, 3, 4] and notice["response"] == "Fin."
    s.kind, s.turn = "task", ["turn-2", ""]
    write("Criterio 5: hecho\n")
    assert told() == [1, 3, 4] and len(agent.prompts) == 0


async def test_work_left_running_is_cancelled_and_end_drops_it(core):
    watcher = client(core, 1, True)
    agent = session(core)
    await run()
    s = core.sessions["s"]
    S.on_update("s", 0, {"sessionUpdate": "tool_call", "toolCallId": "t"})
    assert agent.notified == ["session/cancel"] and s.question
    reply = asyncio.get_running_loop().create_future()
    S._Inbound("s", 0).permission({}, reply)
    assert reply.result() is None
    rid = s.question["id"]
    S.end("s")
    assert {"ev": "resolved", "request": rid, "session": "s", "option": None} in watcher.lines


async def test_it_survives_a_restart(core, monkeypatch):
    session(core)
    await run()
    data = json.loads(json.dumps(saved(core.sessions["s"])))
    again = Core()
    again.persisting = False
    for module in (S, Q):
        monkeypatch.setattr(module, "CORE", again)
    agent = Agent()
    o = S.restore_opts(data)
    again.sessions["s"] = S.Session(
        id="s", conn=agent, session_id="conv", instructed=True, question=o.question
    )
    again.order.append("s")
    out = await Q.respond(o.question["id"], {"text": "sí, la A"}, S.prompt)
    await asyncio.sleep(0.01)
    assert out["ok"] and "sí, la A" in agent.prompts[0]


async def test_a_flows_answer_stays_a_flow_turn(core):
    session(core)
    await run("flow-r1-abc")
    question = core.sessions["s"].question
    assert Q.answer_turn(question).startswith("flow-answer-")


@pytest.mark.parametrize("git", [False, True])
async def test_a_code_card_warns_without_git(core, tmp_path, git):
    session(core)
    if git:
        (tmp_path / ".git").mkdir()
    core.sessions["s"].cwd = str(tmp_path)
    question = Q.ask(core.sessions["s"], {"kind": "code", "title": "c", "detail": "d"})
    assert ("Sin git" in question["card"]["detail"]) is not git


@pytest.mark.parametrize(
    ("kind", "session_kind", "handoff", "turn", "option", "ack"),
    [
        ("code", "task", True, "turn-1", "accept", None),  # it waits for the handoff
        ("review", "task", True, "turn-1", "approve", None),
        ("review", "task", True, "turn-1", "later", True),
        ("review", "task", True, "turn-1", "change", False),
        ("code", "task", True, "turn-1", "later", True),
        ("code", "task", True, "turn-1", "reject", False),  # the agent may rework it
        ("code", None, True, "turn-1", "accept", False),  # it writes the code itself
        ("plan", "task", False, "", "accept", True),  # Eurus' card of commands
        ("plan", "task", False, "turn-1", "accept", False),  # the agent goes on with its plan
    ],
)
async def test_only_what_eurus_carries_out_is_an_acknowledgement(
    core, kind, session_kind, handoff, turn, option, ack
):
    voice = client(core, 1, True)
    agent = session(core)
    agent.replies = []
    core.voices.append(1)
    s = core.sessions["s"]
    s.kind = session_kind
    Q.ask(s, {"kind": kind, "title": "t", "handoff": {"a": 1} if handoff else None}, turn)
    await Q.respond(s.question["id"], {"option": option}, S.prompt)
    await asyncio.sleep(0.01)
    told = [m["notice"] for m in voice.lines if m["ev"] == "notice"]
    assert [n["turnId"].startswith("turn-ack-") for n in told] == ([] if ack is None else [ack])
    assert len(s.held) == (ack is None) and s.question is None


async def test_a_card_that_starts_code_offers_the_models_of_the_moment(core):
    session(core)
    s = core.sessions["s"]
    s.kind = "task"
    listed = [{"modelId": "a", "name": "Grande"}, {"modelId": "b", "name": "Rápido"}]
    s.options = {"models": {"availableModels": listed, "currentModelId": "a"}}
    raw = {"kind": "review", "title": "t", "handoff": {"a": 1}, "model_reason": "es corto"}
    card = Q.ask(s, cards.card({**raw, "model": "rápido"}), "turn-1")["card"]
    assert [m["id"] for m in card["models"]] == ["a", "b"]
    assert (card["model"], card["model_reason"]) == ("b", "es corto")
    refused = await Q.respond(s.question["id"], {"option": "approve", "model": "z"}, S.prompt)
    assert refused["error"] == "model_unavailable" and s.question
    s.question = None
    card = Q.ask(s, cards.card({**raw, "model": "retirado"}), "turn-1")["card"]
    assert card["model"] == "a" and "model_reason" not in card


@pytest.mark.parametrize(("via", "prefix"), [("screen", "turn-seen-"), ("voice", "turn-1")])
async def test_an_answer_given_on_screen_makes_a_seen_turn(core, via, prefix):
    voice = client(core, 1, True)
    agent = session(core)
    agent.replies = []
    core.voices.append(1)
    Q.ask(core.sessions["s"], {"kind": "choice", "title": "t"}, "turn-1")
    await Q.respond(core.sessions["s"].question["id"], {"option": "a", "via": via}, S.prompt)
    await asyncio.sleep(0.01)
    (notice,) = [m["notice"] for m in voice.lines if m["ev"] == "notice"]
    assert notice["turnId"].startswith(prefix)


async def test_a_held_acknowledgement_does_not_hide_the_work_it_travels_with(core):
    session(core)
    s, sent = core.sessions["s"], []
    s.held = [{"message": "a", "turn": "turn-1-x"}, {"message": "b", "turn": "turn-ack-2-y"}]

    async def prompt(sid, content, turn, *_):
        sent.append(turn)

    await Q.deliver(s, prompt)
    assert sent == ["turn-1-x"]


# ── Cards with fields ───────────────────────────────────────────────────────

FORM = """```eurus-card
{"kind": "form", "title": "Publicar", "parts": [
 {"id": "canal", "type": "one", "label": "Canal", "options": ["Estable", "Beta"]},
 {"id": "nota", "type": "text", "label": "Nota", "optional": true}], "send": "Publicar"}
```"""


async def asked_form(core) -> tuple[Agent, dict]:
    agent = session(core)
    agent.replies[:] = [FORM]
    await run()
    return agent, core.sessions["s"].question


async def op(core, name, **args) -> dict:
    return await server.handle(1, name, args)


def beta(rev=0) -> dict:
    return {"rev": rev, "ops": [{"op": "set", "at": "canal", "value": "Beta"}]}


async def test_a_form_changes_live_without_reaching_the_agent(core):
    viewer, old = client(core, 1, True), client(core, 2, False)
    agent, q = await asked_form(core)
    assert q["userOnly"] and q["rev"] == 0 and q["values"] == {}
    out = await op(core, "card", request=q["id"], by="user", via="screen", **beta())
    changed = [{"at": "canal", "value": "Beta", "by": "user"}]
    assert out == {"ok": True, "rev": 1, "changed": changed}
    event = next(m for m in viewer.lines if m.get("ev") == "card")
    assert (event["rev"], event["values"], event["via"]) == (1, {"canal": "Beta"}, "screen")
    assert not any(m.get("ev") == "card" for m in old.lines)
    assert len(agent.prompts) == 1 and core.sessions["s"].question["rev"] == 1
    seen = len(viewer.lines)
    assert (await op(core, "card", request=q["id"], ops=[{"op": "x"}]))["error"] == "unsupported"
    assert (await op(core, "card", request="q-otra", **beta()))["error"] == "already_answered"
    assert len(viewer.lines) == seen  # a refused change is nobody else's business


async def test_a_form_is_sent_whole_with_the_last_changes_and_only_by_the_user(core):
    agent, q = await asked_form(core)
    rid = q["id"]
    refused = await op(core, "respond", request=rid, option="send", by="eurus")
    assert refused["error"] == "user_only"
    empty = await op(core, "respond", request=rid, option="send")
    assert empty == {"ok": False, "error": "missing", "missing": ["canal"]}
    bad = {"rev": 0, "ops": [{"op": "set", "at": "canal", "value": "Alfa"}]}
    assert (await op(core, "respond", request=rid, option="send", **bad))["error"] == "invalid"
    assert core.sessions["s"].question is not None
    assert (await op(core, "respond", request=rid, option="send", **beta()))["ok"]
    await asyncio.sleep(0.01)
    assert '"value": "Beta"' in agent.prompts[1] and len(agent.prompts) == 2


async def test_a_form_survives_a_restart_with_what_was_chosen(core):
    _, q = await asked_form(core)
    await op(core, "card", request=q["id"], **beta())
    again = S.restore_opts(json.loads(json.dumps(saved(core.sessions["s"])))).question
    assert again["values"] == {"canal": "Beta"} and again["rev"] == 1
    assert cards.card(again["card"]) == again["card"]


async def test_other_cards_take_no_operations(core):
    session(core)
    await run()
    q = core.sessions["s"].question
    assert "rev" not in q
    assert (await op(core, "card", request=q["id"], **beta()))["error"] == "unsupported"


async def test_a_list_and_a_task_checklist_live_in_the_host(core):
    core_session = session(core)
    core.sessions["s"].task = "eurus/voz"
    core_session.replies[:] = [
        '```eurus-card\n{"kind": "form", "title": "Compra", "parts": ['
        '{"type": "checklist"}, {"id": "l", "type": "list", "label": "L", "rows": ["a", "b"]}]}'
        "\n```"
    ]
    await run()
    q = core.sessions["s"].question
    assert q["card"]["parts"][0]["task"] == "eurus/voz"
    gone = [{"op": "remove", "at": "l.r1"}, {"op": "remove", "at": "l.r2"}]
    assert (await op(core, "card", request=q["id"], ops=gone))["ok"]
    empty = await op(core, "respond", request=q["id"], option="send")
    assert empty["missing"] == ["l"]  # the checklist does not hold it back
    again = S.restore_opts(json.loads(json.dumps(saved(core.sessions["s"])))).question
    core.sessions["s"].question = again
    assert (await op(core, "card", request=q["id"], ops=[{"op": "undo"}]))["ok"]
    assert (await op(core, "respond", request=q["id"], option="send"))["ok"]
    await asyncio.sleep(0.01)
    assert '{"id": "r1", "text": "a"}' in core_session.prompts[1]
