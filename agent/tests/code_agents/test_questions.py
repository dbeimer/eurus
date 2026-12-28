"""The host's pause: nothing but one answer reaches a session that asked."""

import asyncio
import json

import pytest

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
    s.busy = True
    out = await Q.respond(s.question["id"], {"option": "a"}, S.prompt)
    assert out == {"ok": False, "error": "busy"} and s.question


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
