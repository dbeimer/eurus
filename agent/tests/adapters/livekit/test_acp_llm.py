"""`AcpLLM` against a fake ACP host (add-acp-llm-provider)."""

import asyncio
import base64
import contextlib
import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from livekit import rtc
from livekit.agents import (
    Agent,
    APIConnectionError,
    APIConnectOptions,
    APITimeoutError,
    function_tool,
    llm,
)
from livekit.agents.voice.generation import INSTRUCTIONS_MESSAGE_ID

from eurus.adapters.livekit import acp_llm, factory
from eurus.adapters.livekit import conversation_context as cc
from eurus.adapters.livekit.context import reset_context
from eurus.adapters.mcp.manager import MCPManager, passes
from eurus.agent.tool_search import ATTACHED, STALE_NOTE, index_told
from eurus.application import context_files
from eurus.application.state import ConversationState
from eurus.code_agents.client import CoreUnavailable
from eurus.config.mcp import ServerConfig

pytestmark = pytest.mark.asyncio

FAST = APIConnectOptions(max_retry=0, retry_interval=0, timeout=5)


class FakeHost:
    """The ACP host's socket as `CoreClient.call` sees it. `turn(host, content)` plays a turn."""

    def __init__(self, turn=None, sid="s1"):
        self.listeners, self.on_connect, self.calls = [], [], []
        self.turn = turn or say("hola")
        self.sid, self.exists, self.fail_prompt = sid, False, None

    def emit(self, ev, **kw):
        for cb in list(self.listeners):
            cb({"ev": ev, "id": acp_llm.SESSION, "sub": acp_llm.SUB, **kw})

    async def call(self, op, **args):
        self.calls.append((op, args))
        if op == "open":
            existed, self.exists = self.exists, True
            return {"session": acp_llm.SESSION, "existed": existed, "init": {"sessionId": self.sid}}
        if op == "end":
            self.exists = False
        if op == "reset":
            self.sid += "r"
            return {"sessionId": self.sid}
        if op == "prompt":
            if self.fail_prompt:
                return {"session": acp_llm.SESSION, "error": self.fail_prompt}
            self.turn_id = args["turnId"]
            asyncio.get_running_loop().call_soon(
                lambda: asyncio.ensure_future(self.turn(self, args["content"]))
            )
            return {"session": acp_llm.SESSION, "turnId": args["turnId"]}
        return {"ok": True}

    def ops(self, op):
        return [a for o, a in self.calls if o == op]

    def chunk(self, text):
        update = {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}}
        self.emit("update", update=update)

    def end(self, **kw):
        self.emit("turn_ended", turnId=self.turn_id, stopReason="end_turn", **kw)


def say(*texts):
    async def turn(host, _content):
        host.emit(
            "update",
            update={
                "sessionUpdate": "agent_thought_chunk",
                "content": {"type": "text", "text": "pienso"},
            },
        )
        for t in texts:
            host.chunk(t)
        host.end()

    return turn


def make(tmp_path, host, **kw):
    return acp_llm.AcpLLM(
        client=host, mark_path=tmp_path / "acp_llm.json", skills_dir=tmp_path / "skills", **kw
    )


def ctx(*messages):
    c = llm.ChatContext()
    c.add_message(role="system", content="Eres Eurus, responde breve.")
    for m in messages:
        c.add_message(role="user", content=m)
    return c


async def collect(provider, chat_ctx, tools=None, conn=FAST):
    stream = provider.chat(chat_ctx=chat_ctx, tools=tools or [], conn_options=conn)
    text, calls = "", []
    async with stream:
        async for chunk in stream:
            if chunk.delta and chunk.delta.content:
                text += chunk.delta.content
            if chunk.delta and chunk.delta.tool_calls:
                calls += chunk.delta.tool_calls
    return text, calls


@function_tool
async def get_time(city: str) -> str:
    """Hora actual en una ciudad."""
    return "las 10"


# ── 3.1 turno de solo texto ──────────────────────────────────────────────────


async def test_text_only_turn(tmp_path):
    host = FakeHost(say("Ho", "la."))
    provider = make(tmp_path, host)
    text, calls = await collect(provider, ctx("hola"))
    assert (text, calls) == ("Hola.", [])
    (opened,) = host.ops("open")
    assert (
        opened["llm"] is True and opened["id"] == "eurus-llm" and opened["profile"] == "Claude Code"
    )
    mcp = opened["mcpServers"][0]
    assert mcp["type"] == "http" and mcp["url"].startswith("http://127.0.0.1:")
    assert host.ops("attach") == [{"id": "eurus-llm", "sub": "llm"}]
    assert host.ops("prompt")[0]["turnId"].startswith("llm-")
    await provider.aclose()


async def test_text_after_a_native_tool_is_not_glued(tmp_path):
    async def turn(host, _content):
        host.chunk("Voy a mirar.")
        host.emit("update", update={"sessionUpdate": "tool_call", "kind": "execute"})
        host.chunk("Hay")
        host.chunk(" tres.")
        host.end()

    provider = make(tmp_path, FakeHost(turn))
    assert await collect(provider, ctx("mira")) == ("Voy a mirar. Hay tres.", [])
    await provider.aclose()


@pytest.mark.parametrize("ending", ["text", "end", "error"])
async def test_own_tools_say_what_is_being_done(tmp_path, ending):
    state, seen = ConversationState(), []

    async def turn(host, _content):
        async def step(**update):
            host.emit("update", update=update)
            await asyncio.sleep(0.01)
            seen.append(state.doing)

        await step(sessionUpdate="tool_call", toolCallId="a", kind="read", title="Read")
        path = [{"path": "/x/EuWindow.tsx"}]  # arrives with the second event
        await step(sessionUpdate="tool_call_update", toolCallId="a", locations=path)
        await step(sessionUpdate="tool_call_update", toolCallId="a", status="completed")
        await step(sessionUpdate="tool_call", toolCallId="b", kind="execute", title="Terminal")
        await step(sessionUpdate="tool_call_update", toolCallId="a", status="completed")
        if ending == "text":
            host.chunk("Listo.")
            await step(sessionUpdate="tool_call_update", toolCallId="b", status="completed")
        if ending == "error":
            host.emit("error", message="boom")
        else:
            host.end()

    provider = make(tmp_path, FakeHost(turn))
    provider.state = state
    with contextlib.suppress(APIConnectionError):
        await collect(provider, ctx("mira"))
    reading, command = "Leyendo EuWindow.tsx", "Ejecutando un comando"
    expected = ["Leyendo", reading, reading, command, command]
    assert seen == expected + ([""] if ending == "text" else [])
    assert state.doing == ""
    await provider.aclose()


async def test_cancelling_the_turn_stops_saying_it(tmp_path):
    async def turn(host, _content):
        host.emit("update", update={"sessionUpdate": "tool_call", "kind": "search"})

    state = ConversationState()
    provider = make(tmp_path, FakeHost(turn))
    provider.state = state
    reply = asyncio.ensure_future(collect(provider, ctx("busca")))
    for _ in range(100):
        if state.doing:
            break
        await asyncio.sleep(0.01)
    assert state.doing == "Buscando"
    reply.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await reply
    for _ in range(100):
        if not state.doing:
            break
        await asyncio.sleep(0.01)
    assert state.doing == ""
    await provider.aclose()


async def test_the_agent_usage_fills_the_context(tmp_path):
    async def turn(host, _content):
        host.emit("update", update={"sessionUpdate": "usage_update", "used": 900, "size": 2000})
        host.emit("update", update={"sessionUpdate": "usage_update", "used": 950})
        host.chunk("hola")
        host.end()

    provider = make(tmp_path, FakeHost(turn))
    provider.state = ConversationState()
    await collect(provider, ctx("hola"))
    assert (provider.state.context_tokens, provider.state.context_window) == (900, 2000)
    await provider.aclose()


async def test_effort_is_set_once_per_agent_session(tmp_path):
    host = FakeHost()
    provider = make(tmp_path, host, effort="low")
    c = ctx("hola")
    await collect(provider, c)
    c.add_message(role="user", content="¿y tú?")
    await collect(provider, c)
    effort = {"id": "eurus-llm", "configId": "effort", "value": "low"}
    assert host.ops("set_option") == [effort]
    await collect(provider, ctx("otra conversación"))
    assert len(host.ops("reset")) == 1 and host.ops("set_option") == [effort, effort]
    await provider.aclose()


async def test_tuning_opens_the_agent_and_a_change_reopens_it(tmp_path):
    host = FakeHost()
    await collect(make(tmp_path, host, model="haiku", max_tokens=4096), ctx("hola"))
    assert host.ops("open")[0]["tuning"] == {"thinking": "disabled", "maxTokens": 4096}
    assert host.ops("set_option")[0]["value"] == "low"
    await collect(make(tmp_path, host, model="haiku", effort="high"), ctx("hola"))
    assert host.ops("end") == [{"id": "eurus-llm"}] and host.ops("open")[1]["tuning"] == {}
    assert host.ops("set_option")[-1]["value"] == "high"


async def test_build_llm_acp_needs_no_key(monkeypatch):
    for key in ("EURUS_OPENAI_API_KEY", "EURUS_OPENROUTER_API_KEY", "EURUS_ANTHROPIC_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    brain = await factory.build_llm("acp", None, {"profile": "Codex"})
    assert isinstance(brain, acp_llm.AcpLLM) and brain.model == "Codex" and brain._timeout == 30
    assert not factory.provider_available("acp")


# ── 3.2 contexto incremental ─────────────────────────────────────────────────


async def test_clean_start_then_only_whats_new(tmp_path):
    host = FakeHost()
    provider = make(tmp_path, host)
    c = ctx("hola")
    await collect(provider, c)
    first = host.ops("prompt")[0]["content"]
    assert "Eres Eurus" in first and "hola" in first
    assert host.ops("reset") == []  # brand new agent session: nothing to reset
    c.add_message(role="assistant", content="hola")
    c.add_message(role="user", content="qué hora es")
    await collect(provider, c)
    assert host.ops("prompt")[1]["content"] == "qué hora es"


async def test_invalid_mark_resets(tmp_path):
    host = FakeHost()
    host.exists = True
    (tmp_path / "acp_llm.json").write_text(
        json.dumps(
            {
                "sessionId": "s1",
                "lastItemId": "gone",
                "profile": "Claude Code",
                "model": None,
                "tuning": {},
            }
        )
    )
    provider = make(tmp_path, host)
    await collect(provider, ctx("otra conversación"))
    assert len(host.ops("reset")) == 1
    assert "Eres Eurus" in host.ops("prompt")[0]["content"]
    assert json.loads((tmp_path / "acp_llm.json").read_text())["sessionId"] == "s1r"


async def test_discarded_preemptive_turn_keeps_the_session(tmp_path):
    """A preemptive reply's user message never reaches the history: no reset for that."""
    host = FakeHost()
    provider = make(tmp_path, host)
    c = ctx("hola")
    await collect(provider, c)
    c.add_message(role="assistant", content="hola")
    preemptive = c.copy()
    preemptive.add_message(role="user", content="qué hora")  # LiveKit's temporary message
    await collect(provider, preemptive)
    c.add_message(role="user", content="qué hora es")  # the final one, another id
    await collect(provider, c)
    assert host.ops("reset") == []
    assert host.ops("prompt")[2]["content"] == "qué hora es"


async def test_worker_restart_sends_only_new(tmp_path):
    host = FakeHost()
    c = ctx("hola")
    await collect(make(tmp_path, host), c)
    c.add_message(role="assistant", content="hola")
    c.add_message(role="user", content="sigue")
    restarted = make(tmp_path, host)  # new process, same mark on disk
    await collect(restarted, c)
    assert host.ops("prompt")[1]["content"] == "sigue"
    assert host.ops("open")[1]["resume"] == "s1"


async def test_interrupted_reply_tells_what_was_heard(tmp_path):
    host = FakeHost()
    provider = make(tmp_path, host)
    c = ctx("cuéntame algo")
    await collect(provider, c)
    c.add_message(role="assistant", content="Había una vez", interrupted=True)
    c.add_message(role="user", content="para")
    await collect(provider, c)
    content = host.ops("prompt")[1]["content"]
    assert "solo oyó «Había una vez»" in content and content.endswith("para")


# ── 3.3 ida y vuelta de una tool por MCP ─────────────────────────────────────


async def mcp(entry, method, params=None, token=None):
    headers = {"Authorization": token or entry["headers"][0]["value"]}
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    async with aiohttp.ClientSession() as s, s.post(entry["url"], json=body, headers=headers) as r:
        return r.status, (await r.json() if r.status == 200 else None)


async def test_tool_round_trip(tmp_path):
    results = []

    async def turn(host, _content):
        entry = host.ops("open")[0]["mcpServers"][0]
        _, listed = await mcp(entry, "tools/list")
        results.append(listed["result"]["tools"])
        host.chunk("Miro. ")
        _, called = await mcp(
            entry, "tools/call", {"name": "get_time", "arguments": {"city": "Lima"}}
        )
        results.append(called["result"])
        host.chunk("Son las 10.")
        host.end()

    host = FakeHost(turn)
    provider = make(tmp_path, host)
    c = ctx("qué hora es en Lima")
    text, calls = await collect(provider, c, [get_time])
    assert text == "Miro. " and calls[0].name == "get_time"
    assert json.loads(calls[0].arguments) == {"city": "Lima"}
    tools = results[0]
    assert (
        tools[0]["name"] == "get_time" and tools[0]["description"] == "Hora actual en una ciudad."
    )
    assert tools[0]["inputSchema"]["properties"]["city"]["type"] == "string"
    # LiveKit runs the tool and calls chat() again with its output.
    c.items.append(
        llm.FunctionCall(call_id=calls[0].call_id, name="get_time", arguments=calls[0].arguments)
    )
    c.items.append(
        llm.FunctionCallOutput(
            call_id=calls[0].call_id, name="get_time", output="las 10", is_error=False
        )
    )
    text, _ = await collect(provider, c, [get_time])
    assert text == "Son las 10."
    assert results[1] == {"content": [{"type": "text", "text": "las 10"}], "isError": False}
    assert len(host.ops("prompt")) == 1  # same ACP turn
    await provider.aclose()


async def test_mcp_requires_token(tmp_path):
    host = FakeHost()
    provider = make(tmp_path, host)
    await collect(provider, ctx("hola"))
    entry = host.ops("open")[0]["mcpServers"][0]
    assert (await mcp(entry, "tools/list", token="Bearer nope"))[0] == 401
    skills = host.ops("open")[0]["skills"]
    assert (tmp_path / "skills" / "skills").is_dir() and skills == str(tmp_path / "skills")
    await provider.aclose()


async def test_the_other_servers_go_straight_to_the_agent(tmp_path):
    seen = []

    async def upstream(request):
        seen.append((request.headers.get("Authorization"), await request.text()))
        return web.Response(text="data: hola", headers={"Mcp-Session-Id": "s9"})

    app = web.Application()
    app.router.add_post("/mcp", upstream)
    server = TestServer(app)
    await server.start_server()

    async def token(connection, refresh):
        return {"ok": connection == "cursos", "access_token": "secreto", "expires_at": None}

    def config(id, **kw):
        kw = {"transport": "streamable_http", "url": str(server.make_url("/mcp")), **kw}
        return ServerConfig(id, **kw)

    configs = [
        config("cua", transport="stdio", command="cua", args=("mcp",), env={"K": "v"}),
        config("plano", headers={"X": "1"}),
        config("cursos", oauth="cursos"),
        config("sin_sesion", oauth="otro"),
    ]
    silent = Mock(initialize=AsyncMock(), list_tools=AsyncMock(return_value=[]), aclose=AsyncMock())
    manager = await MCPManager(
        configs, token_source=token, direct=True, client_factory=lambda *_, **__: silent
    ).start()
    assert manager.tools == [] and manager.status["sin_sesion"] == "needs_auth"
    host = FakeHost()
    provider = make(tmp_path, host)
    provider.mcp = manager
    await provider.warm([])
    first, cua, plain, courses = host.ops("open")[0]["mcpServers"]
    assert first["name"] == "eurus-llm"
    env = [{"name": "K", "value": "v"}]
    assert cua == {"name": "cua", "command": "cua", "args": ["mcp"], "env": env}
    assert plain["url"] == str(server.make_url("/mcp")) and plain["type"] == "http"
    assert "secreto" not in json.dumps(courses) and courses["url"].endswith("/relay/cursos")
    assert (await mcp(courses, "ping", token="Bearer nope"))[0] == 401
    async with aiohttp.ClientSession() as http:
        headers = {h["name"]: h["value"] for h in courses["headers"]}
        async with http.post(courses["url"], data="{}", headers=headers) as answer:
            assert await answer.text() == "data: hola" and answer.headers["Mcp-Session-Id"] == "s9"
    assert seen == [("Bearer secreto", "{}")]
    await manager.remove_server("cua")
    await collect(provider, ctx("hola"))
    names = [m["name"] for m in host.ops("open")[-1]["mcpServers"]]
    assert names == ["eurus-llm", "plano", "cursos"]
    await provider.aclose()
    await server.close()


async def test_a_server_acp_cannot_express_stays_with_eurus():
    base = ServerConfig("x", "stdio", command="x")
    assert passes(base)
    for kw in ({"transport": "sse"}, {"cwd": "/x"}, {"context": "pdf"}, {"disabled_tools": {"a"}}):
        assert not passes(replace(base, **kw))


# ── 3.4 cancelación ──────────────────────────────────────────────────────────


async def test_close_mid_turn_sends_cancel(tmp_path):
    async def slow(host, _content):
        host.chunk("Empiezo")

    host = FakeHost(slow)
    provider = make(tmp_path, host)
    stream = provider.chat(chat_ctx=ctx("habla"), conn_options=FAST)
    async for chunk in stream:
        assert chunk.delta.content == "Empiezo"
        break
    await stream.aclose()
    await asyncio.sleep(0)
    assert host.ops("cancel") == [{"id": "eurus-llm"}]


PIXEL = "data:image/png;base64,iVBORw0KGgo="
BLOCK = {"type": "image", "data": "iVBORw0KGgo=", "mimeType": "image/png"}


def attach(c, image=PIXEL):
    content = ["Here is the image.", llm.ImageContent(image=image)]
    c.add_message(role="user", content=content, extra={ATTACHED: True})


async def test_look_at_screen_answers_with_the_image_in_the_same_turn(tmp_path):
    results = []

    async def turn(host, _content):
        entry = host.ops("open")[0]["mcpServers"][0]
        params = {"name": "get_time", "arguments": {"city": "Lima"}}
        _, called = await mcp(entry, "tools/call", params)
        results.append(called["result"]["content"])
        host.chunk("Veo un editor.")
        host.end()

    host = FakeHost(turn)
    provider = make(tmp_path, host)
    c = ctx("mira mi pantalla")
    _, calls = await collect(provider, c, [get_time])
    call = {"call_id": calls[0].call_id, "name": "get_time"}
    c.items.append(llm.FunctionCall(**call, arguments="{}"))
    attach(c, rtc.VideoFrame(16, 16, rtc.VideoBufferType.RGBA, bytes(16 * 16 * 4)))
    c.items.append(llm.FunctionCallOutput(**call, output="frame attached", is_error=False))
    text, _ = await collect(provider, c, [get_time])
    assert text == "Veo un editor."
    said, note, image = results[0]
    assert (said["text"], note["text"]) == ("frame attached", "Here is the image.")
    assert image["mimeType"] == "image/jpeg" and base64.b64decode(image["data"])[:2] == b"\xff\xd8"
    assert len(host.ops("prompt")) == 1 and not host.ops("cancel")
    await provider.aclose()


async def test_answer_note_keeps_turn(tmp_path):
    results = []

    async def turn(host, _content):
        entry = host.ops("open")[0]["mcpServers"][0]
        params = {"name": "get_time", "arguments": {"city": "Lima"}}
        _, called = await mcp(entry, "tools/call", params)
        results.append(called["result"]["content"])
        host.chunk("Vale.")
        host.end()

    host = FakeHost(turn)
    provider = make(tmp_path, host)
    c = ctx("hora en Lima")
    _, calls = await collect(provider, c, [get_time])
    call = {"call_id": calls[0].call_id, "name": "get_time"}
    c.items.append(llm.FunctionCall(**call, arguments="{}"))
    c.add_message(role="user", content="Ya respondido en pantalla.", extra={ATTACHED: True})
    c.items.append(llm.FunctionCallOutput(**call, output="12:00", is_error=False))
    text, _ = await collect(provider, c, [get_time])
    assert text == "Vale."
    assert [b["text"] for b in results[0]] == ["12:00", "Ya respondido en pantalla."]
    assert len(host.ops("prompt")) == 1 and not host.ops("cancel")
    await provider.aclose()


async def test_attached_images_go_as_blocks(tmp_path):
    host = FakeHost()
    provider = make(tmp_path, host)
    c = ctx()
    attach(c)
    c.add_message(role="user", content="¿qué es?")
    await collect(provider, c)
    attach(c)
    c.add_message(role="user", content="¿y esta?")
    await collect(provider, c)
    first, second = (p["content"] for p in host.ops("prompt"))
    assert [b["type"] for b in first] == ["text", "image", "text"] and first[1] == BLOCK
    assert first[2]["text"].startswith("Usuario: ¿qué es?")
    assert second == [
        {"type": "text", "text": "Here is the image."},
        BLOCK,
        {"type": "text", "text": "¿y esta?"},
    ]
    await provider.aclose()


async def test_an_agent_without_images_is_told_so(tmp_path):
    c = ctx()
    attach(c)
    prompt = acp_llm.full_prompt(c.items, sees=False)
    assert isinstance(prompt, str) and "no puedes ver" in prompt


async def test_user_speaks_with_a_pending_call(tmp_path):
    replies = []

    async def turn(host, content):
        if content.endswith("déjalo"):
            host.chunk("Vale.")
            host.end()
            return
        entry = host.ops("open")[0]["mcpServers"][0]
        _, called = await mcp(
            entry, "tools/call", {"name": "get_time", "arguments": {"city": "Lima"}}
        )
        replies.append(called["result"])

    host = FakeHost(turn)
    provider = make(tmp_path, host)
    c = ctx("hora en Lima")
    _, calls = await collect(provider, c, [get_time])
    c.items.append(
        llm.FunctionCall(call_id=calls[0].call_id, name="get_time", arguments=calls[0].arguments)
    )
    c.add_message(role="user", content="déjalo")
    text, _ = await collect(provider, c, [get_time])
    assert text == "Vale."
    for _ in range(100):  # the cancelled MCP reply travels back over HTTP
        if replies:
            break
        await asyncio.sleep(0.01)
    assert replies[0]["isError"] is True and "Cancelada" in replies[0]["content"][0]["text"]
    assert host.ops("cancel") == [{"id": "eurus-llm"}]
    assert len(host.ops("prompt")) == 2


# ── 3.5 errores ──────────────────────────────────────────────────────────────


async def test_agent_died_retries_reopening_the_same_session(tmp_path):
    attempts = []

    async def turn(host, content):
        attempts.append(content)
        if len(attempts) == 1:
            host.emit("error", message="Agent process exited (signal 9)")
            return
        host.chunk("Aquí estoy.")
        host.end()

    host = FakeHost(turn)
    provider = make(tmp_path, host)
    conn = APIConnectOptions(max_retry=1, retry_interval=0, timeout=5)
    text, _ = await collect(provider, ctx("hola"), conn=conn)
    assert text == "Aquí estoy."
    assert attempts[0] == attempts[1]  # the same turn again
    assert host.ops("open")[1]["resume"] == "s1"
    assert len(host.ops("attach")) == 2


async def test_no_answer_times_out_and_cancels(tmp_path):
    async def silent(host, _content):
        pass

    host = FakeHost(silent)
    provider = make(tmp_path, host, timeout=0.1)
    with pytest.raises(APITimeoutError):
        await collect(provider, ctx("hola"), conn=APIConnectOptions(max_retry=0, timeout=10))
    await asyncio.sleep(0)
    assert host.ops("cancel") == [{"id": "eurus-llm"}]


async def test_no_host_binary_names_install(tmp_path):
    class NoHost(FakeHost):
        async def call(self, op, **args):
            raise CoreUnavailable("ACP host could not start: boom")

    provider = make(tmp_path, NoHost())
    with pytest.raises(APIConnectionError, match="host ACP.*could not start"):
        await collect(provider, ctx("hola"))


async def test_unknown_profile_names_the_setting(tmp_path):
    class BadProfile(FakeHost):
        async def call(self, op, **args):
            if op == "open":
                raise RuntimeError('Unknown profile "Robot". Available: claude, Codex')
            return await super().call(op, **args)

    provider = make(tmp_path, BadProfile(), profile="Robot")
    with pytest.raises(APIConnectionError, match="pipeline.acp.profile.*claude, Codex"):
        await collect(provider, ctx("hola"))


async def test_profile_change_ends_the_old_session(tmp_path):
    host = FakeHost()
    await collect(make(tmp_path, host), ctx("hola"))
    await collect(make(tmp_path, host, profile="Codex"), ctx("hola"))
    assert host.ops("end") == [{"id": "eurus-llm"}]
    assert "resume" not in host.ops("open")[1] and host.ops("open")[1]["profile"] == "Codex"


async def test_busy_cancels_waits_for_the_old_turn_and_resends(tmp_path):
    # A preemptive turn the user cut is still closing in the agent when the real one goes out.
    host = FakeHost()
    original = host.call

    async def call(op, **args):
        if op == "prompt" and not host.ops("prompt"):
            host.calls.append((op, args))
            return {"session": acp_llm.SESSION, "error": "busy"}
        if op == "cancel":
            asyncio.get_running_loop().call_soon(
                lambda: host.emit("turn_ended", turnId="old", stopReason="cancelled")
            )
        return await original(op, **args)

    host.call = call
    provider = make(tmp_path, host)
    text, _ = await collect(provider, ctx("hola"))
    assert text == "hola"
    assert [o for o, _ in host.calls if o in ("prompt", "cancel")] == ["prompt", "cancel", "prompt"]
    await provider.aclose()


async def test_warm_opens_at_start_and_the_first_turn_needs_no_reset(tmp_path):
    host = FakeHost()
    provider = make(tmp_path, host)
    await provider.warm([get_time])
    assert len(host.ops("open")) == 1 and host.ops("prompt") == []
    assert list(provider._bridge.tools) == ["get_time"]  # listed once, when the session opens
    text, _ = await collect(provider, ctx("hola"))
    assert text == "hola" and host.ops("reset") == []
    await provider.aclose()


async def test_tool_changes_reach_the_agent_as_list_changed(tmp_path):
    host = FakeHost()
    provider = make(tmp_path, host)
    await provider.warm([])
    entry = host.ops("open")[0]["mcpServers"][0]
    auth = {h["name"]: h["value"] for h in entry["headers"]}
    async with aiohttp.ClientSession() as http:
        async with http.get(entry["url"], headers={"Authorization": "Bearer nope"}) as denied:
            assert denied.status == 401
        async with http.get(entry["url"], headers=auth) as stream:
            assert stream.headers["Content-Type"] == "text/event-stream"
            provider._bridge.tools = {}  # same list: nothing is sent
            text, _ = await collect(provider, ctx("hora"), tools=[get_time])  # a new tool
            line = b""
            while not line.startswith(b"data:"):
                line = await asyncio.wait_for(stream.content.readline(), 2)
            assert json.loads(line[5:])["method"] == "notifications/tools/list_changed"
            _, listed = await mcp(entry, "tools/list")
            assert [t["name"] for t in listed["result"]["tools"]] == ["get_time"]
    await provider.aclose()


# ── conversación nueva, compactar y listas caducadas ─────────────────────────


def live(*messages):
    """A history whose instructions have LiveKit's fixed id, as in a call."""
    c = llm.ChatContext()
    c.add_message(role="system", content="Eres Eurus.", id=INSTRUCTIONS_MESSAGE_ID)
    for role, text in messages:
        c.add_message(role=role, content=text)
    return c


def in_call(provider, c):
    executor = SimpleNamespace(drain=AsyncMock(), _pending_updates=[], _reply_task=None)
    activity = SimpleNamespace(_tool_executor=executor, _speech_tasks=[], _rt_session=None)
    agent = Agent(instructions="Eres Eurus.", chat_ctx=c)
    return SimpleNamespace(
        llm=provider, current_agent=agent, _activity=activity, interrupt=AsyncMock()
    )


async def test_new_conversation_resets_the_agent_session(tmp_path):
    host = FakeHost()
    provider = make(tmp_path, host)
    c = live(("user", "secreto viejo"))
    await collect(provider, c)
    late = provider.chat(chat_ctx=c, conn_options=FAST)  # of the old one, still to run
    session = in_call(provider, c)
    await reset_context(session)
    async with late:
        async for _ in late:
            pass
    new = session.current_agent.chat_ctx.copy()
    new.add_message(role="user", content="tema nuevo")
    await collect(provider, new)
    assert len(host.ops("reset")) == 1
    sent = host.ops("prompt")[-1]["content"]
    assert "Eres Eurus." in sent and "tema nuevo" in sent and "secreto viejo" not in sent
    new.add_message(role="user", content="sigue")  # and from there, only what is new
    await collect(provider, new)
    assert len(host.ops("reset")) == 1 and host.ops("prompt")[-1]["content"] == "sigue"
    await provider.aclose()


async def test_forget_before_the_first_turn_resets_nothing(tmp_path):
    host = FakeHost()
    provider = make(tmp_path, host)
    provider.forget()  # nothing opened yet: no mark that looks like another profile's
    await collect(provider, live(("user", "hola")))
    assert host.ops("reset") == [] and host.ops("end") == []
    await provider.aclose()


async def test_compact_resets_the_agent_session_with_the_summary(tmp_path, monkeypatch):
    monkeypatch.setattr(context_files, "DIR", tmp_path / "conversations")
    context_files.start()
    host = FakeHost(say("resumen breve"))
    provider = make(tmp_path, host)
    c = live(("user", "historia larguísima"))
    await collect(provider, c)
    session = in_call(provider, c)
    runtime = SimpleNamespace(
        agent=session.current_agent, session=session, state=ConversationState()
    )
    assert await cc.compact(runtime) == "compacted"
    after = runtime.agent.chat_ctx.copy()
    after.add_message(role="user", content="sigamos")
    await collect(provider, after)
    assert len(host.ops("reset")) == 1
    sent = host.ops("prompt")[-1]["content"]
    assert cc.COMPACTED + "resumen breve" in sent and "sigamos" in sent
    assert "historia larguísima" not in sent
    await provider.aclose()


def ask_list(c, call_id, mark, size=21_000):
    out = json.dumps({"ok": True, "tasks": [mark + "x" * size]})
    c.items.append(llm.FunctionCall(call_id=call_id, name="task", arguments='{"action": "list"}'))
    c.items.append(llm.FunctionCallOutput(call_id=call_id, name="task", output=out, is_error=False))


async def test_renews_without_old_lists_and_keeps_the_conversation(tmp_path):
    host = FakeHost()
    provider = make(tmp_path, host)
    c = live(("user", "mis tareas"))
    ask_list(c, "a", "PRIMERA")
    c.add_message(role="assistant", content="Tienes una.")
    c.add_message(role="user", content="gracias")
    await collect(provider, index_told(c))
    c.add_message(role="user", content="otra vez")
    ask_list(c, "b", "SEGUNDA")
    await collect(provider, index_told(c))  # a tool just answered: mid-turn
    assert host.ops("reset") == []
    c.add_message(role="user", content="¿y ahora?")
    running = c.copy()
    running.items.insert(-1, llm.FunctionCall(call_id="r", name="acp_send", arguments="{}"))
    await collect(provider, index_told(running))
    assert host.ops("reset") == []  # a call still runs
    c.add_message(role="user", content="dime")
    await collect(provider, index_told(c))
    assert len(host.ops("reset")) == 1
    sent = host.ops("prompt")[-1]["content"]
    assert "PRIMERA" not in sent and STALE_NOTE in sent and "SEGUNDA" in sent
    assert "Tienes una." in sent and "gracias" in sent and "dime" in sent
    c.add_message(role="user", content="vale")
    await collect(provider, index_told(c))
    assert len(host.ops("reset")) == 1 and host.ops("prompt")[-1]["content"] == "vale"
    await provider.aclose()


def told_twice():
    """A long result Eurus told two user turns ago."""
    c = live(("user", "mis tareas"))
    ask_list(c, "a", "PRIMERA")
    c.add_message(role="assistant", content="Tienes una.")
    c.add_message(role="user", content="gracias")
    return c


async def test_live_state_only_when_opening_a_clean_session(tmp_path):
    host = FakeHost()
    provider = make(tmp_path, host)
    now = ["assistant: working"]
    provider.live_state = lambda: now[0]
    c = live(("user", "hola"))
    await collect(provider, c)
    sent = host.ops("prompt")[-1]["content"]
    assert "<estado_actual>\nassistant: working\n</estado_actual>" in sent
    now[0] = "assistant: idle"
    c.add_message(role="user", content="sigue")
    await collect(provider, c)
    assert host.ops("prompt")[-1]["content"] == "sigue"  # the agent keeps its history: no copies
    provider.forget()
    c.add_message(role="user", content="otra")
    await collect(provider, c)
    sent = host.ops("prompt")[-1]["content"]
    assert sent.count("<estado_actual>") == 1 and "idle" in sent and "working" not in sent
    await provider.aclose()


async def test_renews_in_silence_and_keeps_the_dialogue(tmp_path):
    host = FakeHost()
    provider = make(tmp_path, host)
    c = told_twice()
    await collect(provider, c)
    c.add_message(role="assistant", content="De nada.")
    c.add_message(role="user", content="qué hora es")
    await collect(provider, c)
    assert provider.idle and host.ops("reset") == []
    await provider.renew(index_told(c).items)
    assert len(host.ops("reset")) == 1 and len(host.ops("prompt")) == 2  # quiet: nothing is said
    await provider.renew(index_told(c).items)
    assert len(host.ops("reset")) == 1  # once per batch
    c.add_message(role="assistant", content="Las diez.")
    c.add_message(role="user", content="dime")
    await collect(provider, index_told(c, more=False))
    assert len(host.ops("reset")) == 1  # the turn finds it open
    sent = host.ops("prompt")[-1]["content"]
    assert "PRIMERA" not in sent and "ya dicho · ref h" in sent
    for said in ("mis tareas", "Tienes una.", "gracias", "De nada.", "Las diez.", "dime"):
        assert said in sent
    c.add_message(role="user", content="vale")
    await collect(provider, index_told(c, more=False))
    assert host.ops("prompt")[-1]["content"] == "vale"
    await provider.aclose()


async def test_a_failed_renewal_leaves_it_to_the_next_turn(tmp_path):
    host = FakeHost()
    provider = make(tmp_path, host)
    c = told_twice()
    await collect(provider, c)
    c.add_message(role="user", content="otra")
    call = host.call

    async def down(op, **args):
        if op == "reset":
            raise CoreUnavailable("fuera")
        return await call(op, **args)

    host.call = down
    await provider.renew(index_told(c).items)
    host.call = call
    c.add_message(role="user", content="dime")
    await collect(provider, index_told(c, more=False))
    sent = host.ops("prompt")[-1]["content"]
    assert len(host.ops("reset")) == 1 and "Tienes una." in sent and "PRIMERA" not in sent
    await provider.aclose()


@pytest.mark.asyncio
async def test_the_tokens_of_a_turn_reach_the_log(tmp_path):
    from loguru import logger

    async def turn(host, _content):
        host.chunk("hola")
        host.end(tokens={"input": 3, "output": 5, "cacheRead": 90, "cacheWrite": 2})

    lines = []
    sink = logger.add(lines.append, format="{message}")
    try:
        await collect(make(tmp_path, FakeHost(turn)), ctx("hola"))
    finally:
        logger.remove(sink)
    usage = [str(line) for line in lines if "ACP usage" in line]
    assert len(usage) == 1
    assert "input=3 output=5 cache_read=90 cache_write=2" in usage[0]


@pytest.mark.asyncio
async def test_only_the_eager_tools_are_always_loaded(tmp_path):
    provider = make(tmp_path, FakeHost(say("ok")))
    bridge = provider._bridge
    bridge.tools = acp_llm._by_name([get_time])
    assert bridge._list()[0]["_meta"] == {"anthropic/alwaysLoad": True}
    changes = asyncio.Queue()
    bridge._streams.add(changes)
    provider.eager_tools = lambda names: set()
    bridge.tools = acp_llm._by_name([get_time])  # same tools, another list: the agent is told
    assert "_meta" not in bridge._list()[0]
    assert changes.get_nowait()["method"] == "notifications/tools/list_changed"
    provider.eager_tools = lambda names: names
    assert bridge._list()[0]["_meta"] == {"anthropic/alwaysLoad": True}


def test_only_what_changed_something_leaves_a_line():
    at = 1_798_650_000.0
    made = {"sessionUpdate": "tool_call", "kind": "execute", "title": "`eurus session create`\n"}
    assert acp_llm.done_line(made, at).endswith(" `eurus session create`")
    assert acp_llm.done_line({**made, "kind": "read"}, at) is None  # looking leaves nothing
    assert acp_llm.done_line({**made, "title": ""}, at) is None
    assert acp_llm.done_line({**made, "title": "Terminal"}, at) is None  # the placeholder
    typed = {**made, "title": "Terminal", "rawInput": {"command": "mkdir x"}}
    assert acp_llm.done_line(typed, at).endswith(" mkdir x")
    assert acp_llm.done_line({**made, "title": "ls -la ~/proyectos"}, at) is None
    # A lookup that goes on to do something is kept.
    assert acp_llm.done_line({**made, "title": "date; sleep 720; osascript -e x"}, at)
    long = acp_llm.done_line({**made, "title": "x" * 999}, at)
    assert len(long) == len("00:00 ") + acp_llm.DONE_CHARS


@pytest.mark.asyncio
async def test_a_clean_session_is_told_what_the_agent_already_did_itself(tmp_path):
    """The real case: it created a session with a script, the clean session forgot it and it
    created another one for the same thing."""

    async def turn(host, _content):
        def call(call_id, kind, title, **more):
            update = {"sessionUpdate": "tool_call", "toolCallId": call_id, "kind": kind}
            host.emit("update", update={**update, "title": title, **more})

        call("a", "read", "Read notas.md")
        call("b", "execute", "Terminal")  # as Claude Code sends it: the command comes later
        update = {"sessionUpdate": "tool_call_update", "toolCallId": "b", "status": "completed"}
        host.emit("update", update={**update, "rawInput": {"command": "crear-sesion.sh PR 33"}})
        call("c", "execute", "Terminal")
        host.emit("update", update={**update, "toolCallId": "c", "title": "ls -la"})
        host.chunk("Listo.")
        host.end()

    host = FakeHost(turn)
    provider = make(tmp_path, host)
    c = live(("user", "abre una sesión para el PR 33"))
    await collect(provider, c)
    assert acp_llm.DONE_NOTE not in host.ops("prompt")[-1]["content"]  # nothing done yet
    session = in_call(provider, c)
    await reset_context(session)  # a clean agent session: its own calls are gone from it
    new = session.current_agent.chat_ctx.copy()
    new.add_message(role="user", content="¿ya la abriste?")
    await collect(provider, new)
    sent = host.ops("prompt")[-1]["content"]
    assert acp_llm.DONE_NOTE in sent and sent.count("crear-sesion.sh PR 33") == 1
    assert "Read notas.md" not in sent and "Terminal" not in sent and "ls -la" not in sent
    assert sent.index("<ya_hecho>") > sent.index("</instrucciones>")
    new.add_message(role="user", content="vale")  # the same session: not sent again
    await collect(provider, new)
    assert host.ops("prompt")[-1]["content"] == "vale"
    await provider.aclose()


@pytest.mark.asyncio
async def test_a_change_of_the_live_state_rides_with_the_users_turn(tmp_path):
    host = FakeHost()
    provider = make(tmp_path, host)
    notes = ["", "[Estado] cambió: sessions"]
    asked = []
    provider.live_changes = lambda: asked.append(1) or (notes.pop(0) if notes else "")
    c = live(("user", "hola"))
    await collect(provider, c)  # a clean session: it starts from the present
    assert len(asked) == 1 and "[Estado]" not in host.ops("prompt")[-1]["content"]
    c.add_message(role="user", content="¿cómo van?")
    await collect(provider, c)
    assert host.ops("prompt")[-1]["content"] == "¿cómo van?\n\n[Estado] cambió: sessions"
    c.add_message(role="user", content="vale")
    await collect(provider, c)
    assert host.ops("prompt")[-1]["content"] == "vale"  # nothing changed: nothing added
    await provider.aclose()


async def test_a_host_restart_from_its_own_turn_ends_it_and_the_reply_goes_on(tmp_path):
    prompts = []

    async def turn(host, content):
        prompts.append(content)
        if len(prompts) == 1:
            entry = host.ops("open")[0]["mcpServers"][0]
            await mcp(entry, "tools/call", {"name": "get_time", "arguments": {"city": "Lima"}})
            return  # the host died with the call open: this turn never ends
        host.chunk("Reiniciado.")
        host.end()

    host = FakeHost(turn)
    provider = make(tmp_path, host)
    c = ctx("reinicia el host")
    _, calls = await collect(provider, c, [get_time])
    host.exists = False  # the new host does not have the session
    for reconnected in list(host.on_connect):
        await reconnected()
    c.items.append(
        llm.FunctionCall(call_id=calls[0].call_id, name="get_time", arguments=calls[0].arguments)
    )
    c.items.append(
        llm.FunctionCallOutput(
            call_id=calls[0].call_id, name="get_time", output="las 10", is_error=False
        )
    )
    text, again = await asyncio.wait_for(collect(provider, c, [get_time]), 5)
    assert text == "Reiniciado." and not again  # it goes on by itself, the tool is not repeated
    assert len(prompts) == 2 and "las 10" in json.dumps(prompts[1], ensure_ascii=False)
    assert host.ops("open")[1]["resume"] == "s1"
    await provider.aclose()
