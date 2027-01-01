"""An MCP call that acts for the user, against a real AgentSession and a real MCP server."""

import asyncio
import json
import re
import sys
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from livekit.agents import AgentSession, llm
from livekit.agents.llm import ToolError
from livekit.agents.utils import http_context
from livekit.plugins import openai

from eurus.adapters.livekit import tool_events
from eurus.adapters.livekit.acp_rpc import AcpVoice
from eurus.adapters.livekit.action_approval import ActionApprovals
from eurus.adapters.livekit.session import SessionRuntime
from eurus.adapters.mcp.manager import ASKS_ITSELF, MCPManager
from eurus.agent.agent import EurusVoiceAgent
from eurus.application.state import ConversationState
from eurus.config.mcp import ServerConfig, parse_servers, servers_from_client

pytestmark = pytest.mark.asyncio
SERVER = Path(__file__).resolve().parents[2] / "fixtures/mcp_server.py"
TOOLS = {
    "calendar_events": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["read", "create", "update", "delete"]},
            "title": {"type": "string"},
            "startDate": {"type": "string"},
        },
        "required": ["action"],
    },
    "send_message": {
        "type": "object",
        "properties": {"to": {"type": "string"}, "body": {"type": "string"}},
        "required": ["to", "body"],
    },
}
EVENT = {"action": "create", "title": "Dentista", "startDate": "2027-01-04 10:00:00"}


class Script(EurusVoiceAgent):
    """The model: each step calls a tool (name, arguments) or says something."""

    script: deque = deque()

    async def llm_node(self, chat_ctx, tools, model_settings):
        self.names = set(llm.ToolContext(tools).function_tools)
        step = self.script.popleft() if self.script else "ok"
        step = step(chat_ctx) if callable(step) else step
        if isinstance(step, str):
            yield step
            return
        name, arguments = step
        call = llm.FunctionToolCall(name=name, arguments=json.dumps(arguments), call_id=name)
        yield llm.ChatChunk(id="c", delta=llm.ChoiceDelta(role="assistant", tool_calls=[call]))


class World:
    def __init__(self, calls: Path) -> None:
        self.calls_path, self.verdict, self.asked = calls, "YES", []
        self.answer = asyncio.get_running_loop().create_future()
        self.rpcs: list[tuple[str, dict]] = []

    async def rpc(self, *, method, payload, **_):
        self.rpcs.append((method, json.loads(payload)))
        if method == "requestPermissionFromBrain":
            return json.dumps({"optionId": await self.answer})
        return "{}"

    async def ask(self, message: str) -> str:
        self.asked.append(message)
        return self.verdict

    @property
    def calls(self) -> list[str]:
        return self.calls_path.read_text().splitlines() if self.calls_path.exists() else []

    def tool(self, original: str):
        return self.mcp.catalog[("calendar", original)].published_name

    def states(self, name: str) -> list[str]:
        """What the chat showed of a tool's call, in order."""
        return [status for title, status in self.shown if title == name]

    async def say(self, text: str, *script) -> None:
        self.agent.script = deque(script)
        self.voice._user_turn()
        await asyncio.wait_for(
            self.session.generate_reply(user_input=text).wait_for_playout(), timeout=5
        )

    def outputs(self) -> list[str]:
        items = self.session.history.items
        return [i.output for i in items if i.type == "function_call_output"]

    def done(self) -> str:
        return json.loads(self.outputs()[-1])["content"][0]["text"]

    def approve(self, approved=True):

        def step(chat_ctx):
            asked = next(o for o in reversed(self.outputs()) if o.startswith("needs_approval"))
            id = re.search(r"request_id (\w+)", asked)[1]
            option = "accept" if approved else "reject"
            return "permission_choose", {"request_id": id, "option_id": option}

        return step


async def until(predicate):
    async with asyncio.timeout(5):
        while not predicate():
            await asyncio.sleep(0.01)


def server(calls: Path, **kw) -> ServerConfig:
    args = [str(SERVER), "--call-file", str(calls), "--pid-file", str(calls.with_name("pid"))]
    args += ["--tools", json.dumps(TOOLS)]
    return ServerConfig("calendar", "stdio", command=sys.executable, args=tuple(args), **kw)


@asynccontextmanager
async def world(tmp_path, **kw):
    w = World(tmp_path / "calls")
    w.mcp = await MCPManager([server(w.calls_path, **kw)]).start()
    w.session = AgentSession(llm=openai.LLM(api_key="unused"))
    runtime = w.runtime = SessionRuntime(
        w.session, ConversationState(interaction_mode="text"), mcp=w.mcp
    )
    w.agent = runtime.agent = Script(tools=w.mcp.tools)
    room = SimpleNamespace(
        local_participant=SimpleNamespace(perform_rpc=w.rpc, set_attributes=AsyncMock()),
        remote_participants={"mac": SimpleNamespace(identity="mac")},
    )
    judge = SimpleNamespace(ask=w.ask, warm=AsyncMock(), close=AsyncMock())
    try:
        async with http_context.open():
            await runtime.start(w.agent)
            w.voice = w.agent.acp = AcpVoice(room, runtime)
            w.mcp.approvals = ActionApprovals(w.voice, judge)
            w.shown = []

            async def send_text(text, **_):
                event = json.loads(text)
                w.shown.append((event["title"], event["status"]))

            room.local_participant.send_text = send_text
            tool_events.register(room, runtime)
            await w.agent.rebuild()
            yield w
    finally:
        await runtime.aclose()
        await w.mcp.aclose()


async def test_nothing_happens_until_a_spoken_yes_and_then_exactly_what_was_asked(tmp_path):
    async with world(tmp_path) as w:
        events = w.tool("calendar_events")
        await w.say("agenda dentista", (events, EVENT), "¿Creo «Dentista» el lunes a las diez?")
        assert w.calls == [] and w.outputs()[-1].startswith("needs_approval")
        [(method, card)] = w.rpcs
        assert method == "requestPermissionFromBrain"
        assert "Dentista" in card["card"]["detail"] and "calendar_events" in card["question"]
        await w.say("sí, dale", w.approve(), "Creado.")
        assert w.calls == ["calendar_events"] and json.dumps(EVENT) in w.done()
        assert "User: sí, dale" in w.asked[0] and "agenda dentista" not in w.asked[0]
        assert "Dentista" in w.asked[0]
        withdrawn = ("withdrawPermissionFromBrain", {"requestId": card["requestId"]})
        await until(lambda: w.rpcs[-1] == withdrawn)
        w.answer.set_result(None)
        assert await w.voice._choose("accept", card["requestId"]) == "No permission is pending."
        assert len(w.calls) == 1


async def test_the_model_cannot_approve_alone(tmp_path):
    async with world(tmp_path) as w:
        mail = {"to": "ana@x.pe", "body": "Llego tarde"}
        await w.say("escríbele a Ana", (w.tool("send_message"), mail), "¿Lo envío?")
        alone = await w.voice._choose("accept")
        assert alone.startswith("needs_user") and w.asked == []
        for verdict in ("NO", "OTHER", ""):
            w.verdict = verdict
            await w.say("mejor dile que no voy", w.approve(), "¿Entonces?")
            assert w.outputs()[-1].startswith("needs_user") and w.calls == []
        await w.say("déjalo", w.approve(False))
        assert w.outputs()[-1].startswith("Rejected")
        await until(lambda: not w.voice.pending)
        assert w.calls == []


async def test_pressing_the_card_does_it_and_eurus_tells(tmp_path):
    async with world(tmp_path) as w:
        posted = []
        w.voice.queue.post = AsyncMock(side_effect=posted.append)
        await w.say("agenda dentista", (w.tool("calendar_events"), EVENT), "¿Lo creo?")
        w.answer.set_result("accept")
        await until(lambda: posted and posted[-1].source == "approval")
        assert w.calls == ["calendar_events"]
        assert posted[-1].kind == "action_done" and "done" in posted[-1].text
        assert "ya respondió en pantalla" in w.agent.chat_ctx.items[-1].text_content


@pytest.mark.parametrize("answer", ["reject", None])
async def test_rejecting_or_closing_the_card_does_nothing(tmp_path, answer):
    async with world(tmp_path) as w:
        await w.say("agenda dentista", (w.tool("calendar_events"), EVENT), "¿Lo creo?")
        w.answer.set_result(answer)
        await until(lambda: not w.voice.pending)
        await w.say("sí", w.approve())
        assert w.calls == []


@pytest.mark.parametrize(
    ("answer", "spoken", "end"),
    [
        ("accept", None, ["in_progress", "completed"]),
        ("reject", None, ["rejected"]),
        (None, None, ["cancelled"]),
        (None, True, ["in_progress", "completed"]),
        (None, False, ["rejected"]),
    ],
)
async def test_the_chat_shows_it_waiting_and_then_the_outcome(tmp_path, answer, spoken, end):
    async with world(tmp_path) as w:
        events = w.tool("calendar_events")
        await w.say("agenda dentista", (events, EVENT), "¿Lo creo?")
        await until(lambda: w.states(events) == ["in_progress", "needs_approval"])
        if spoken is None:
            w.answer.set_result(answer)
        else:
            await w.say("respuesta", w.approve(spoken), "Listo.")
        await until(lambda: len(w.states(events)) >= 2 + len(end))
        await asyncio.sleep(0.05)
        assert w.states(events)[2:] == end


@pytest.mark.parametrize(
    ("answer", "spoken", "heard"),
    [
        ("accept", False, []),
        ("reject", False, ["rejected"]),
        (None, False, ["cancelled"]),
        (None, True, ["rejected"]),
    ],
)
async def test_who_left_it_on_a_card_hears_that_it_closed_without_a_yes(
    tmp_path, answer, spoken, heard
):
    async with world(tmp_path) as w:
        told, act = [], AsyncMock(return_value="done")
        events = next(t for t in w.mcp.tools if t.id == w.tool("calendar_events"))
        card = await events.hold(EVENT, act, lambda *closed: told.append(closed))
        if not spoken:
            w.answer.set_result(answer)
        else:
            refuse = {"request_id": card, "option_id": "reject"}
            await w.say("no", ("permission_choose", refuse), "Vale.")
        await until(lambda: not w.voice.pending)
        await asyncio.sleep(0.05)
        assert told == [(card, state) for state in heard]
        assert act.await_count == (answer == "accept")


async def test_reading_does_not_wait_and_repeating_the_call_does_not_ask_twice(tmp_path):
    async with world(tmp_path) as w:
        events = w.tool("calendar_events")
        await w.say("¿qué tengo hoy?", (events, {"action": "read"}))
        assert w.calls == ["calendar_events"] and w.rpcs == []
        assert "permission_choose" not in w.agent.names
        await w.say("agenda dentista", (events, EVENT), (events, EVENT), "¿Lo creo?")
        await asyncio.sleep(0.05)
        assert len(w.rpcs) == 1 and len(w.voice.pending) == 1
        await w.say("a ver")
        assert "permission_choose" in w.agent.names


async def test_a_new_conversation_drops_what_waited(tmp_path):
    async with world(tmp_path) as w:
        await w.say("agenda dentista", (w.tool("calendar_events"), EVENT), "¿Lo creo?")
        await w.voice.clear()
        await until(lambda: w.rpcs[-1][0] == "withdrawPermissionFromBrain")
        assert not w.voice.pending


async def test_the_answer_reaches_eurus_under_the_bridge_and_a_core_restart_keeps_it(tmp_path):
    async with world(tmp_path) as w:
        await w.say("agenda dentista", (w.tool("calendar_events"), EVENT), "¿Lo creo?")
        w.runtime.state.bridge = "acp-1"
        assert await w.voice.route_turn("sí") == "sí"
        w.voice.core.call = AsyncMock(return_value={"requests": []})
        await w.voice._on_core_connect()
        assert len(w.voice.pending) == 1


async def test_wrong_arguments_never_reach_the_user(tmp_path):
    async with world(tmp_path) as w:
        await w.say("agenda", (w.tool("calendar_events"), {"action": "invent"}))
        assert "invalid_schema_or_arguments" in w.outputs()[-1] and w.rpcs == []


async def test_policy_and_a_session_with_nobody_to_ask(tmp_path):
    calls = tmp_path / "calls"

    async def run(config, arguments):
        manager = await MCPManager([config]).start()
        try:
            tool = next(t for t in manager.tools if "calendar_events" in t.id)
            assert tool.info.raw_schema["description"].endswith(ASKS_ITSELF) == (
                config.approval != "never"
            )
            return await tool(arguments)
        finally:
            await manager.aclose()

    assert "done" in await run(server(calls), {"action": "read"})
    with pytest.raises(ToolError, match="needs_approval"):
        await run(server(calls), EVENT)
    with pytest.raises(ToolError, match="needs_approval"):
        await run(server(calls, approval="always"), {"action": "read"})
    assert "done" in await run(server(calls, approval="never"), EVENT)


async def test_an_acp_brain_gets_directly_only_the_servers_that_cannot_act(tmp_path):
    calls = tmp_path / "calls"
    config = server(calls)
    manager = await MCPManager([config], direct=True).start()
    try:
        assert manager.direct == {} and len(manager.tools) == 2
        with pytest.raises(ToolError, match="needs_approval"):
            await next(t for t in manager.tools if "send_message" in t.id)({"to": "a", "body": "b"})
    finally:
        await manager.aclose()
    trusted = replace(config, approval="never")
    manager = await MCPManager([trusted], direct=True).start()
    assert list(manager.direct) == ["calendar"] and manager.tools == []
    await manager.aclose()


async def test_approval_comes_from_either_configuration():
    [config] = parse_servers(
        {"servers": {"x": {"transport": "stdio", "command": "x", "approval": "always"}}}
    )
    assert config.approval == "always"
    with pytest.raises(ValueError, match="approval"):
        parse_servers({"servers": {"x": {"transport": "stdio", "command": "x", "approval": "si"}}})
    entry = {"id": "x", "command": "x", "approval": "never"}
    [config] = servers_from_client(json.dumps({"mcpServers": [entry]}))
    assert config.approval == "never"
