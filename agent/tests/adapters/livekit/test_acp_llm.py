"""`AcpLLM` against a fake ACP host (add-acp-llm-provider)."""

import asyncio
import json

import aiohttp
import pytest
from livekit.agents import (
    APIConnectionError,
    APIConnectOptions,
    APITimeoutError,
    function_tool,
    llm,
)

from eurus.adapters.livekit import acp_llm, factory
from eurus.code_agents.client import CoreUnavailable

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
            {"sessionId": "s1", "lastItemId": "gone", "profile": "Claude Code", "model": None}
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


async def test_mcp_requires_token_and_serves_skills(tmp_path):
    skill = tmp_path / "skills" / "devops" / "deploy"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: deploy\n---\nPasos.")
    host = FakeHost()
    provider = make(tmp_path, host)
    await collect(provider, ctx("hola"))
    entry = host.ops("open")[0]["mcpServers"][0]
    assert (await mcp(entry, "tools/list", token="Bearer nope"))[0] == 401
    _, listed = await mcp(entry, "resources/list")
    assert listed["result"]["resources"][0]["uri"] == "skill://devops/deploy"
    _, read = await mcp(entry, "resources/read", {"uri": "skill://devops/deploy"})
    assert "Pasos." in read["result"]["contents"][0]["text"]
    await provider.aclose()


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
