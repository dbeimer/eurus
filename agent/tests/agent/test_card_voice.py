"""A simple spoken order changes the open card in silence; anything else is the brain's."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from livekit.agents import StopResponse, llm

from eurus.adapters import card_voice
from eurus.adapters.livekit.acp_rpc import AcpVoice
from eurus.adapters.livekit.card_orders import CardOrders
from eurus.agent.agent import EurusVoiceAgent
from eurus.application import cards
from eurus.application import questions as Q
from eurus.application.state import ConversationState
from eurus.application.wake import WakeState
from tests.adapters.livekit.test_acp_rpc import make_room, make_runtime

pytestmark = pytest.mark.asyncio

BETA = [{"op": "set", "at": "canal", "value": "Beta"}]


def request(rid="q-1", session="s1", kind="form"):
    parts = [{"id": "canal", "type": "one", "label": "Canal", "options": ["Estable", "Beta"]}]
    card = Q.card({"kind": kind, "title": "Publicar", "parts": parts})
    state = cards.start(card) if kind == "form" else {}
    return {"id": rid, "session": session, "kind": "question", "card": card,
            "userOnly": True, **state}  # fmt: skip


def turn(text):
    return llm.ChatMessage(role="user", content=[text])


class World:
    """Eurus with a host that applies the operations for real."""

    async def open(self, *requests, ops=None):
        self.runtime, _ = make_runtime()
        self.agent = EurusVoiceAgent()
        self.agent.conversation = ConversationState()
        self.runtime.agent = self.agent
        self.held = {r["id"]: r for r in requests}
        self.core = SimpleNamespace(
            call=AsyncMock(side_effect=self.call), listeners=[], on_connect=[]
        )
        self.voice = AcpVoice(make_room(), self.runtime, core=self.core)
        self.voice.route_turn = AsyncMock(side_effect=lambda text: text)
        self.agent.acp = self.voice
        self.interpret = AsyncMock(return_value=ops)
        self.agent.card_orders = CardOrders(self.runtime, self.voice, self.interpret)
        self.agent.rebuild = AsyncMock()
        for r in requests:
            await self.voice._on_core_event({"ev": "request", "request": json.loads(json.dumps(r))})
        return self

    async def call(self, op, **args):
        if op != "card":
            return {"ok": True}
        q = self.held[args["request"]]
        self.held[q["id"]], out = cards.apply(q, args["ops"], args["rev"], args["by"], args["via"])
        return out

    def changes(self):
        return [c for c in self.core.call.await_args_list if c.args[0] == "card"]

    async def say(self, text) -> bool:
        """True when the turn ended without the brain."""
        try:
            await self.agent.on_user_turn_completed(None, turn(text))
        except StopResponse:
            return True
        return False


async def test_a_clear_change_is_applied_in_silence_and_noted():
    w = await World().open(request(), ops=BETA)
    w.agent.on_turn = MagicMock()
    turns = w.voice._user_turns
    assert await w.say("la beta")
    assert w.held["q-1"]["values"] == {"canal": "Beta"}
    assert w.voice._user_turns == turns + 1
    w.agent.on_turn.assert_called_once_with(True)
    w.voice.route_turn.assert_not_awaited()
    w.runtime.session.say.assert_not_called()
    noted = w.agent.chat_ctx.items[-1].text_content
    assert noted.startswith("la beta") and "Beta" in noted


@pytest.mark.parametrize("ops", [None, [{"op": "set", "at": "canal", "value": "Alfa"}]])
async def test_a_doubt_or_a_refused_change_goes_to_the_brain(ops):
    w = await World().open(request(), ops=ops)
    assert not await w.say("la otra")
    assert w.held["q-1"]["values"] == {}
    w.voice.route_turn.assert_awaited_once()


async def test_only_with_one_card_and_nothing_else_waiting():
    for others in ([request("q-2", "s2")], [request("q-2", "s2", kind="input")]):
        w = await World().open(request(), *others, ops=BETA)
        assert not await w.say("la beta")
        w.interpret.assert_not_called()
    w = await World().open(request(kind="input"), ops=BETA)
    assert not await w.say("la beta") and not w.changes()


async def test_asleep_or_dictating_the_card_is_not_touched():
    w = await World().open(request(), ops=BETA)
    w.agent.enable_wake(WakeState(aliases=["euros"]))
    assert await w.say("la beta") and not w.changes()
    w.agent.wake.set_awake(True)
    w.agent.dictation = True
    assert await w.say("la beta") and not w.changes()


async def test_bridged_what_is_said_never_closes_the_card():
    w = await World().open(request(), ops=None)
    w.runtime.state.bridge = "s1"
    assert not w.voice.takes("¿cuál me conviene?")  # Eurus', though the session is bridged
    assert not await w.say("¿cuál me conviene?")
    assert not any(c.args[0] == "respond" for c in w.core.call.await_args_list)
    w.runtime.state.bridge = "s2"
    assert w.voice.takes("la beta") and w.voice.questions.form() is None


async def test_it_asks_once_for_the_same_words_and_again_if_they_grow():
    w = await World().open(request(), ops=BETA)
    w.agent.card_orders.start("la beta")
    assert await w.say("la beta")
    assert w.interpret.await_count == 1
    w.agent.card_orders.start("pon")
    await w.say("pon la estable")
    assert w.interpret.call_args.args[0] == "pon la estable"


async def test_the_brain_changes_it_in_silence_and_only_the_user_sends_it():
    w = await World().open(request())
    tool = w.voice.questions._answer_tool
    w.runtime.session.llm = SimpleNamespace(provider="anthropic", model="m")
    with pytest.raises(StopResponse):
        await tool({"ops": BETA, "rev": 0})
    assert w.held["q-1"]["values"] == {"canal": "Beta"}
    bad = json.loads(await tool({"ops": [{"op": "set", "at": "x", "value": 1}]}))
    assert bad["code"] == "not_found" and bad["candidates"] == ["canal"]
    w.runtime.session.llm = SimpleNamespace(provider="acp", model="m")
    assert json.loads(await tool({"ops": [{"op": "select", "at": "canal"}]}))["ok"]
    assert json.loads(await tool({"option": "send"}))["code"] == "user_only"
    w.voice._user_turn()
    assert json.loads(await tool({"option": "send", "ops": BETA}))["ok"]
    assert w.core.call.await_args.kwargs["ops"] == BETA


async def test_a_change_from_the_screen_is_known_without_a_word():
    w = await World().open(request())
    w.runtime.session.generate_reply.reset_mock()
    msg = {"ev": "card", "request": "q-1", "rev": 2, "values": {"canal": "Beta"}, "selected": None,
           "history": []}  # fmt: skip
    await w.voice._on_core_event(msg)
    await w.voice._on_core_event({**msg, "rev": 1, "values": {}})  # late
    listed = json.loads(await w.voice.questions._answer_tool({}))["questions"][0]
    assert listed["values"] == {"canal": "Beta"} and listed["rev"] == 2
    await asyncio.sleep(0)
    w.runtime.session.generate_reply.assert_not_called()


@pytest.mark.parametrize(
    ("answer", "ops"),
    [
        ('```json\n{"kind": "simple", "ops": [{"op": "undo"}]}\n```', [{"op": "undo"}]),
        ('{"kind": "other"}', None),
        ('{"kind": "simple", "ops": []}', None),
        ('{"kind": "simple", "ops": [{"op": "send"}]}', None),
        ("no sé", None),
        ("", None),
    ],
)
async def test_what_the_model_may_answer(answer, ops):
    assert card_voice.read(answer) == ops


async def test_without_a_direct_model_there_is_no_fast_way():
    assert card_voice.create("acp", None) is None


# ── Rows, order, comparison and the checklist of a task ─────────────────────

NEW_PARTS = [
    {"id": "compra", "type": "list", "label": "Compra", "rows": ["Pan", "Leche", "Café"]},
    {"id": "trabajo", "type": "table", "label": "Trabajo", "columns": ["Tarea", "Estado"],
     "rows": [["login", "Login", "En curso"]]},
    {"id": "prio", "type": "order", "label": "Prioridad", "options": ["Voz", "App"]},
    {"id": "plan", "type": "compare", "label": "Plan", "options": ["A", "B"]},
    {"id": "crit", "type": "checklist", "label": "Criterios", "task": "eurus/voz"},
]  # fmt: skip


def rich(rid="q-1"):
    card = Q.card({"kind": "form", "title": "Todo", "parts": NEW_PARTS})
    return {"id": rid, "session": "s1", "kind": "question", "card": card, "userOnly": True,
            **cards.start(card)}  # fmt: skip


class Tasks:
    """The task engine, with one task."""

    def __init__(self):
        self.list = [
            {"text": "Pasa", "state": "open", "by_user": False, "done": False},
            {"text": "Se ve", "state": "open", "by_user": True, "done": False},
        ]
        self.acts = []

    def resolve(self, ref):
        return "eurus", SimpleNamespace(id=ref.partition("/")[2])

    def points(self, project, task_id):
        return self.list

    async def act(self, p, by_user):
        assert by_user
        self.acts.append(p)
        self.list[p["index"]]["done"] = not p["open"]
        return {"ok": True}


@pytest.mark.parametrize(
    ("ops", "part", "value"),
    [
        ([{"op": "add", "at": "compra", "value": "Té", "before": "r1"}], "compra",
         ["Té", "Pan", "Leche", "Café"]),
        ([{"op": "remove", "at": "compra.r1"}, {"op": "remove", "at": "compra.r3"}], "compra",
         ["Leche"]),
        ([{"op": "move", "at": "compra.r3", "before": "r1"}], "compra", ["Café", "Pan", "Leche"]),
        ([{"op": "set", "at": "trabajo.login.Estado", "value": "Hecho"}], "trabajo",
         [{"id": "login", "Tarea": "Login", "Estado": "Hecho"}]),
        ([{"op": "move", "at": "prio.App", "before": "Voz"}], "prio", ["App", "Voz"]),
        ([{"op": "set", "at": "plan", "value": "B"}], "plan", "B"),
    ],
)  # fmt: skip
async def test_new_parts_are_changed_the_same_way_in_silence_and_undone(ops, part, value):
    w = await World().open(rich(), ops=ops)
    before = json.loads(json.dumps(w.held["q-1"]["values"]))
    assert await w.say("lo que sea")
    got = w.held["q-1"]["values"][part]
    assert ([r["text"] for r in got] if part == "compra" else got) == value
    w.runtime.session.say.assert_not_called()
    assert not any(c.args[0] == "respond" for c in w.core.call.await_args_list)  # never sent
    w.interpret.return_value = [{"op": "undo"}]
    assert await w.say("deshaz eso")
    assert w.held["q-1"]["values"] == before


async def test_a_point_of_the_task_is_ticked_in_the_task_and_undone():
    w = await World().open(rich(), ops=[{"op": "set", "at": "crit.2", "value": True}])
    w.voice.questions.tasks = tasks = Tasks()
    assert await w.say("la segunda ya está")
    assert w.interpret.call_args.args[2]["crit"][1]["text"] == "Se ve"  # the model saw them
    assert tasks.acts == [
        {"action": "check_point", "ref": "eurus/voz", "index": 1, "open": False}]  # fmt: skip
    assert not w.changes()
    w.interpret.return_value = [{"op": "undo"}]
    assert await w.say("no, quítala")
    assert not tasks.list[1]["done"] and not w.changes()


@pytest.mark.parametrize(
    "ops",
    [
        [{"op": "set", "at": "crit.1", "value": True}],  # a command validates it
        [{"op": "set", "at": "crit.9", "value": True}],
        [{"op": "set", "at": "crit.2", "value": True}, {"op": "remove", "at": "compra.r1"}],
        [{"op": "remove", "at": "crit.2"}],
        [{"op": "add", "at": "prio", "value": "Web"}],
    ],
)
async def test_what_cannot_be_done_to_new_parts_goes_to_the_brain(ops):
    w = await World().open(rich(), ops=ops)
    w.voice.questions.tasks = tasks = Tasks()
    before = w.held["q-1"]["values"]
    assert not await w.say("hazlo")
    assert w.held["q-1"]["values"] == before and not tasks.acts


async def test_the_brain_reads_the_card_numbered_and_never_ticks_by_itself():
    w = await World().open(rich())
    w.voice.questions.tasks = tasks = Tasks()
    tool = w.voice.questions._answer_tool
    parts = json.loads(await tool({}))["questions"][0]["parts"]
    assert parts[0]["value"]["2"] == {"id": "r2", "text": "Leche"}
    assert parts[4]["points"]["2"] == {"text": "Se ve", "state": "open", "by_user": True}
    tick = {"ops": [{"op": "set", "at": "crit.2", "value": True}]}
    assert json.loads(await tool(tick))["code"] == "invalid" and not tasks.acts
    w.voice._user_turn()
    with pytest.raises(StopResponse):
        await tool(tick)
    assert tasks.list[1]["done"]


async def test_without_tasks_the_checklist_is_empty_and_the_rest_works():
    w = await World().open(rich(), ops=[{"op": "remove", "at": "compra.r1"}])
    assert await w.say("quita el pan")
    assert w.interpret.call_args.args[2] == {"crit": []}


async def test_the_fast_way_shows_the_model_the_rows_and_reads_its_operations(monkeypatch):
    """The whole call, with the model simulated."""
    from eurus.adapters.livekit import factory

    asked = []

    class Stream:
        def __init__(self, answer):
            self.answer = answer

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def __aiter__(self):
            yield SimpleNamespace(delta=SimpleNamespace(content=self.answer), usage=None)

    class Brain:
        def chat(self, chat_ctx, conn_options):
            asked.append(chat_ctx.items[-1].text_content)
            ops = [{"op": "remove", "at": "compra.r1"}, {"op": "remove", "at": "compra.r2"}]
            return Stream(json.dumps({"kind": "simple", "ops": ops}))

    monkeypatch.setattr(factory, "provider_available", lambda provider: True)
    monkeypatch.setattr(factory, "build_llm", AsyncMock(return_value=Brain()))
    w = await World().open(rich())
    w.agent.card_orders.interpret = card_voice.create("anthropic", "m")
    assert await w.say("quita el pan y la leche")
    assert [r["text"] for r in w.held["q-1"]["values"]["compra"]] == ["Café"]
    assert '"2": {"id": "r2", "text": "Leche"}' in asked[0]
