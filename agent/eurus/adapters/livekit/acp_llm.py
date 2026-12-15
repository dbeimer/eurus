"""`pipeline.llm_provider: acp`: a code agent of the ACP host as the voice brain.

A LiveKit `LLM` that only translates: `chat()` becomes a turn of the host session `eurus-llm`
and its events become `ChatChunk`s. Turns, history, interruptions, retries and tool execution
stay LiveKit's. The agent reaches Eurus's tools through a local MCP server announced when the
session opens; a tool call there becomes a `function_call` that LiveKit runs, and its output
answers the pending MCP call on the next `chat()`. Contract: docs/acp.md.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import secrets
import time
from collections import deque
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from aiohttp import web
from livekit.agents import APIConnectionError, APITimeoutError, llm
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS, NOT_GIVEN, APIConnectOptions
from loguru import logger

from eurus.adapters.livekit.tool_server import schema_of
from eurus.code_agents import client as acp_client
from eurus.config.paths import ACP_LLM_PATH, SKILLS_DIR

SESSION = "eurus-llm"
MCP_NAME = "eurus-llm"
SUB = "llm"
BUSY_WAIT = 10.0  # seconds for a cancelled turn to close before the new prompt
CANCELLED = "Cancelada: el usuario volvió a hablar antes de que terminara."


# ── MCP server (inside the provider) ────────────────────────────────────────


@dataclass
class _Call:
    call_id: str
    name: str
    arguments: dict
    reply: asyncio.Future = field(
        default_factory=lambda: asyncio.get_running_loop().create_future()
    )


class McpBridge:
    """Streamable-HTTP MCP on 127.0.0.1 with a per-process token: `tools/list` gives the
    tools of the last `chat()`, `tools/call` waits for LiveKit's result, skills are resources.
    When the tools change, the agent's GET stream gets `notifications/tools/list_changed`."""

    def __init__(self, on_call, skills_dir: Path = SKILLS_DIR) -> None:
        self._tools: dict[str, Any] = {}
        self._listed = "[]"  # the `tools/list` the agent was last told about
        self._streams: set[asyncio.Queue] = set()  # open GET streams (server → agent)
        self._on_call, self._skills = on_call, skills_dir
        self.token = secrets.token_urlsafe(32)
        self.url = ""
        self._runner: web.AppRunner | None = None

    @property
    def tools(self) -> dict[str, Any]:
        return self._tools

    @tools.setter
    def tools(self, tools: dict[str, Any]) -> None:
        self._tools = tools
        listed = json.dumps(self._list(), sort_keys=True)
        if listed != self._listed:
            self._listed = listed
            logger.debug("ACP LLM | tools cambiadas, aviso a {} stream(s)", len(self._streams))
            for queue in self._streams:
                queue.put_nowait({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})

    @property
    def entry(self) -> dict:
        """The ACP `mcpServers` entry."""
        auth = {"name": "Authorization", "value": f"Bearer {self.token}"}
        return {"type": "http", "name": MCP_NAME, "url": self.url, "headers": [auth]}

    async def start(self) -> None:
        if self._runner is not None:
            return
        app = web.Application()
        app.router.add_post("/mcp", self._post)
        app.router.add_get("/mcp", self._get)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]  # noqa: SLF001
        self.url = f"http://127.0.0.1:{port}/mcp"

    async def close(self) -> None:
        for queue in self._streams:
            queue.put_nowait(None)
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None

    def _authorized(self, request: web.Request) -> bool:
        header = request.headers.get("Authorization", "")
        return secrets.compare_digest(header, f"Bearer {self.token}")

    async def _get(self, request: web.Request) -> web.StreamResponse:
        """SSE stream for the server's own messages: only `tools/list_changed`."""
        if not self._authorized(request):
            return web.Response(status=401)
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        queue: asyncio.Queue = asyncio.Queue()
        self._streams.add(queue)
        logger.debug("ACP LLM | el agente escucha cambios de tools (GET /mcp)")
        try:
            while (msg := await queue.get()) is not None:
                await response.write(f"event: message\ndata: {json.dumps(msg)}\n\n".encode())
        except ConnectionError:
            pass  # the agent went away
        finally:
            self._streams.discard(queue)
        return response

    async def _post(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return web.Response(status=401)
        try:
            msg = await request.json()
        except ValueError:
            return web.Response(status=400)
        if "id" not in msg:  # notification
            return web.Response(status=202)
        try:
            result = await self._handle(msg.get("method", ""), msg.get("params") or {})
            body = {"jsonrpc": "2.0", "id": msg["id"], "result": result}
        except LookupError as exc:
            body = {
                "jsonrpc": "2.0",
                "id": msg["id"],
                "error": {"code": -32602, "message": str(exc)},
            }
        return web.json_response(body)

    async def _handle(self, method: str, params: dict) -> dict:
        if method == "initialize":
            return {
                "protocolVersion": params.get("protocolVersion", "2025-06-18"),
                "capabilities": {"tools": {"listChanged": True}, "resources": {}},
                "serverInfo": {"name": MCP_NAME, "version": "1"},
            }
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": self._list()}
        if method == "tools/call":
            name = params.get("name", "")
            if name not in self.tools:
                raise LookupError(f"unknown tool: {name}")
            call = _Call(f"acp-{secrets.token_hex(6)}", name, params.get("arguments") or {})
            self._on_call(call)
            output, is_error = await call.reply
            return {"content": [{"type": "text", "text": output}], "isError": is_error}
        if method == "resources/list":
            return {"resources": [self._resource(p) for p in self._skill_files()]}
        if method == "resources/read":
            uri = params.get("uri", "")
            path = next((p for p in self._skill_files() if self._uri(p) == uri), None)
            if path is None:
                raise LookupError(f"unknown resource: {uri}")
            text = path.read_text(encoding="utf-8")
            return {"contents": [{"uri": uri, "mimeType": "text/markdown", "text": text}]}
        raise LookupError(f"unknown method: {method}")

    def _list(self) -> list[dict]:
        schemas = [schema_of(t) for t in self._tools.values()]
        return [
            {"name": s["name"], "description": s["description"], "inputSchema": s["parameters"]}
            for s in schemas
        ]

    def _skill_files(self) -> list[Path]:
        return sorted(self._skills.rglob("SKILL.md")) if self._skills.is_dir() else []

    def _uri(self, path: Path) -> str:
        return f"skill://{path.parent.relative_to(self._skills).as_posix()}"

    def _resource(self, path: Path) -> dict:
        return {"uri": self._uri(path), "name": path.parent.name, "mimeType": "text/markdown"}


# ── Persistent mark ─────────────────────────────────────────────────────────


def _load_mark(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_mark(path: Path, mark: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(mark), encoding="utf-8")
    tmp.replace(path)


# ── What a turn carries ─────────────────────────────────────────────────────


def _text(item) -> str:
    return (getattr(item, "text_content", None) or "").strip()


def _line(item) -> str | None:
    """One chat item as the agent reads it in a full history."""
    if item.type == "message":
        text = _text(item)
        if not text:
            return None
        who = {"user": "Usuario", "assistant": "Eurus"}.get(item.role, "Sistema")
        heard = " (interrumpido; el usuario solo oyó esto)" if item.interrupted else ""
        return f"{who}{heard}: {text}"
    if item.type == "function_call":
        return f"Eurus llamó {item.name}({item.arguments})"
    if item.type == "function_call_output":
        return f"Resultado de {item.name}: {item.output}"
    return None


def full_prompt(items: list) -> str:
    """Clean start: the instructions and the whole conversation."""
    head = [i for i in items if i.type == "message" and i.role in ("system", "developer")]
    rest = [line for i in items if i not in head and (line := _line(i))]
    parts = []
    if head:
        parts.append(
            "<instrucciones>\n" + "\n\n".join(_text(i) for i in head) + "\n</instrucciones>"
        )
    if rest:
        parts.append("<conversacion>\n" + "\n".join(rest) + "\n</conversacion>")
    parts.append("Responde al último mensaje del usuario.")
    return "\n\n".join(parts)


def new_items(items: list, delivered: set[str]) -> list[str]:
    """What the session did not generate: user and system messages, interrupted replies (what
    the user heard) and tool outputs it never received."""
    out = []
    for i in items:
        if i.type == "message" and i.role == "user" and _text(i):
            out.append(_text(i))
        elif i.type == "message" and i.role in ("system", "developer") and _text(i):
            out.append(f"[Sistema] {_text(i)}")
        elif i.type == "message" and i.role == "assistant" and i.interrupted:
            out.append(f"[Te interrumpieron: el usuario solo oyó «{_text(i)}»]")
        elif i.type == "function_call_output" and i.call_id not in delivered:
            out.append(f"[Resultado de {i.name}: {i.output}]")
    return out


# ── The provider ────────────────────────────────────────────────────────────


class AcpLLM(llm.LLM):
    def __init__(
        self,
        *,
        profile: str = "Claude Code",
        model: str | None = None,
        timeout: float = 30.0,
        client=None,
        mark_path: Path = ACP_LLM_PATH,
        skills_dir: Path = SKILLS_DIR,
    ) -> None:
        super().__init__()
        self._profile, self._model, self._timeout = profile, model, timeout
        self._client, self._mark_path = client, mark_path
        self._mark = _load_mark(mark_path)
        self._bridge = McpBridge(self._on_mcp_call, skills_dir)
        self._inbox: deque[dict] = deque()
        self._wake = asyncio.Event()
        self._pending: dict[str, _Call] = {}  # MCP calls LiveKit runs, by call_id
        self._delivered: set[str] = set()  # outputs the agent got through MCP
        # Item ids the agent session already has. A preemptive or cancelled turn's user message
        # never lands in the history (LiveKit makes a new one), so the newest of these anchors
        # the next diff instead of resetting the session.
        # ponytail: grows with the conversation; trim if a call ever lasts thousands of items.
        self._seen: set[str] = set()
        self._turn: str | None = None  # ACP turn in progress
        self._attached = False
        self._listening = False
        self._lock = asyncio.Lock()
        self._unused = False  # opened by `warm` and nothing sent yet: the first turn is fresh

    @property
    def model(self) -> str:
        return self._model or self._profile

    @property
    def provider(self) -> str:
        return "acp"

    def chat(
        self,
        *,
        chat_ctx: llm.ChatContext,
        tools: list | None = None,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
        parallel_tool_calls=NOT_GIVEN,
        tool_choice=NOT_GIVEN,
        extra_kwargs=NOT_GIVEN,
    ) -> AcpLLMStream:
        # An agent's first text takes longer than an API's (D9).
        conn_options = replace(conn_options, timeout=self._timeout)
        return AcpLLMStream(self, chat_ctx=chat_ctx, tools=tools or [], conn_options=conn_options)

    async def aclose(self) -> None:
        self._fail_pending()
        await self._bridge.close()
        if self._listening:
            with contextlib.suppress(ValueError):
                self._core().listeners.remove(self._on_event)
        await super().aclose()

    # ── plumbing ─────────────────────────────────────────────────────────────

    def _core(self):
        if self._client is None:
            self._client = acp_client.get()
        return self._client

    def _push(self, ev: dict) -> None:
        self._inbox.append(ev)
        self._wake.set()

    def _on_event(self, msg: dict) -> None:
        if msg.get("id") == SESSION and msg.get("sub") == SUB:
            if msg.get("ev") in ("error", "closed"):
                self._attached = False
            self._push(msg)

    def _on_mcp_call(self, call: _Call) -> None:
        self._push({"ev": "mcp_call", "call": call})

    async def _next(self, timeout: float | None) -> dict:
        while not self._inbox:
            self._wake.clear()
            if timeout is None:
                await self._wake.wait()
            else:
                await asyncio.wait_for(self._wake.wait(), timeout)
        return self._inbox.popleft()

    async def _settle(self, timeout: float) -> None:
        """Waits until the agent closes the turn in progress; drops what it sends meanwhile."""
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        with contextlib.suppress(TimeoutError):
            while (await self._next(end - loop.time())).get("ev") != "turn_ended":
                pass

    def _fail_pending(self, text: str = CANCELLED) -> None:
        for call in self._pending.values():
            if not call.reply.done():
                call.reply.set_result((text, True))
        self._pending.clear()

    def _save(self, **mark) -> None:
        self._mark = {**self._mark, **mark}
        _save_mark(self._mark_path, self._mark)

    async def _call(self, op: str, **args) -> dict:
        try:
            return await self._core().call(op, **args)
        except acp_client.CoreUnavailable as exc:
            raise APIConnectionError(f"host ACP: {exc}", retryable=False) from exc
        except (ConnectionError, TimeoutError) as exc:
            raise APIConnectionError(f"host ACP: {exc}") from exc

    async def _open(self) -> tuple[str, bool]:
        """Opens (or reuses) `eurus-llm`; returns its sessionId and whether it was a brand new
        agent session (nothing to reset)."""
        core = self._core()
        if not self._listening:
            core.listeners.append(self._on_event)
            core.on_connect.append(self._reattach)
            self._listening = True
        await self._bridge.start()
        mark = self._mark
        if mark.get("profile", self._profile) != self._profile or mark.get("model") != self._model:
            # Another agent or model configured: the old session goes (D2).
            await self._call("end", id=SESSION)
            self._mark = mark = {}
            self._attached = False
        args = {
            "id": SESSION,
            "llm": True,
            "profile": self._profile,
            "mcpServers": [self._bridge.entry],
        }
        if self._model:
            args["model"] = self._model
        try:
            try:
                out = await self._call("open", **args, **_resume(mark))
            except RuntimeError:
                if not mark.get("sessionId"):
                    raise
                out = await self._call("open", **args)  # the saved session did not load
                mark = {}
        except RuntimeError as exc:
            if "Unknown profile" in str(exc):
                raise APIConnectionError(f"pipeline.acp.profile: {exc}", retryable=False) from exc
            raise APIConnectionError(f"host ACP: {exc}") from exc
        sid = (out.get("init") or {}).get("sessionId") or ""
        fresh = not out.get("existed") and not mark.get("sessionId")
        if not out.get("existed"):
            self._attached = False
        if not self._attached:
            await self._call("attach", id=SESSION, sub=SUB)
            self._attached = True
        self._save(profile=self._profile, model=self._model)
        return sid, fresh

    def _since(self, items: list) -> list | None:
        """Items after the newest one the agent session has; None when it has none of them."""
        last = self._mark.get("lastItemId")
        for j in range(len(items) - 1, -1, -1):
            if items[j].id == last or items[j].id in self._seen:
                return items[j + 1 :]
        return None

    async def warm(self, tools: list) -> None:
        """Opens the agent session when Eurus starts: the first turn does not wait for it, and
        its models and modes are there for Settings from the start. The tools go in now so the
        agent's first `tools/list` already has them."""
        async with self._lock:
            self._bridge.tools = _by_name(tools)
            try:
                _, self._unused = await self._open()
            except APIConnectionError as exc:
                logger.warning("ACP LLM | no se pudo abrir la sesión al arrancar | {}", exc)

    async def _reattach(self) -> None:
        self._attached = False

    def _cancel(self) -> None:
        self._turn = None
        self._fail_pending()
        task = asyncio.ensure_future(self._call("cancel", id=SESSION))
        task.add_done_callback(lambda t: t.cancelled() or t.exception())


def _by_name(tools: list) -> dict:
    return {
        schema_of(t)["name"]: t
        for t in tools
        if isinstance(t, llm.FunctionTool | llm.RawFunctionTool)
    }


def _resume(mark: dict) -> dict:
    return {"resume": mark["sessionId"]} if mark.get("sessionId") else {}


class AcpLLMStream(llm.LLMStream):
    def __init__(self, acp: AcpLLM, **kw) -> None:
        super().__init__(acp, **kw)
        self._acp = acp
        self._retry_on_chunk_sent = False  # after text, an error is final (D8)

    async def _run(self) -> None:
        acp = self._acp
        async with acp._lock:
            # ponytail: a change reaches the agent (list_changed) as this turn starts, just
            # before its prompt; push from Agent.rebuild if the agent re-lists too late.
            acp._bridge.tools = _by_name(self._tools)
            items = list(self._chat_ctx.items)
            last = items[-1].id if items else None
            previous = dict(acp._mark)
            try:
                if not await self._continue(items):
                    await self._send(items)
                acp._save(lastItemId=last)
                await self._read()
            except asyncio.CancelledError:
                if acp._turn is not None:
                    acp._cancel()  # the user spoke over it (D7); no wait for the host
                raise
            except (APITimeoutError, APIConnectionError) as exc:
                if isinstance(exc, APITimeoutError):
                    acp._cancel()
                if not self._event_ch.output_sent:
                    # The retry sends the same turn again, to the same agent session.
                    acp._save(lastItemId=previous.get("lastItemId"))
                raise

    async def _continue(self, items: list) -> bool:
        """With MCP calls pending: when the context only adds their outputs, they answer the
        open ACP turn. Anything else (the user spoke) cancels them for a new turn."""
        acp = self._acp
        if not acp._pending or acp._turn is None:
            return False
        since = acp._since(items) or []
        outputs = {i.call_id: i for i in since if i.type == "function_call_output"}
        answered = set(acp._pending) <= set(outputs)
        if answered and not new_items(_others(since, acp._pending), acp._delivered):
            for call_id, call in list(acp._pending.items()):
                out = outputs[call_id]
                call.reply.set_result((str(out.output), bool(out.is_error)))
                acp._delivered.add(call_id)
            acp._pending.clear()
            return True
        acp._cancel()
        return False

    async def _send(self, items: list) -> None:
        acp = self._acp
        sid, fresh = await acp._open()
        fresh, acp._unused = fresh or acp._unused, False
        mark = acp._mark
        since = acp._since(items) if mark.get("sessionId") == sid else None
        if since is None:
            if not fresh:
                reset = await acp._call("reset", id=SESSION)
                sid = reset.get("sessionId") or sid
            content = full_prompt(items)
            acp._seen = set()
        else:
            content = "\n\n".join(new_items(since, acp._delivered))
            if not content:
                content = full_prompt(items)  # nothing new is still a turn to answer
        acp._save(sessionId=sid)
        acp._seen.update(i.id for i in items)
        acp._inbox.clear()  # what was left of an earlier turn or a load replay
        turn = f"llm-{secrets.token_hex(6)}"
        out = await acp._call("prompt", id=SESSION, content=content, turnId=turn, sub=SUB)
        if out.get("error") == "busy":
            # The turn before (a preemptive one the user cut) is still closing in the agent:
            # `cancel` does not wait for it, so wait for its end and send once more.
            await acp._call("cancel", id=SESSION)
            await acp._settle(BUSY_WAIT)
            out = await acp._call("prompt", id=SESSION, content=content, turnId=turn, sub=SUB)
        if out.get("error"):
            if out["error"] != "busy":
                acp._attached = False
            raise APIConnectionError(f"host ACP: {out['error']}")
        acp._turn = turn

    async def _read(self) -> None:
        start, stats = time.monotonic(), {"thoughts": 0, "first_text": None}
        turn = self._acp._turn or "-"  # turn_ended clears it before the log
        try:
            await self._read_loop(stats, start)
        finally:
            ft = stats["first_text"]
            logger.info(
                "ACP LLM | turno {} | perfil {} | thought chunks {} | primer texto {}",
                turn,
                self._acp._profile,
                stats["thoughts"],
                f"{ft - start:.2f}s" if ft else "sin texto",
            )

    async def _read_loop(self, stats: dict, start: float) -> None:
        acp = self._acp
        first = True
        while True:
            try:
                ev = await acp._next(self._conn_options.timeout if first else None)
            except TimeoutError:
                raise APITimeoutError("el agente ACP no respondió a tiempo") from None
            first = False
            kind = ev.get("ev")
            if kind == "mcp_call":
                self._emit_call(ev["call"])
                # Calls the agent made together go out in the same step.
                while acp._inbox and acp._inbox[0].get("ev") == "mcp_call":
                    self._emit_call(acp._inbox.popleft()["call"])
                return
            if kind == "update":
                update = ev.get("update") or {}
                content = update.get("content") or {}
                if update.get("sessionUpdate") == "agent_thought_chunk":
                    stats["thoughts"] += 1
                if (
                    update.get("sessionUpdate") == "agent_message_chunk"
                    and content.get("type") == "text"
                ):
                    stats["first_text"] = stats["first_text"] or time.monotonic()
                    self._event_ch.send_nowait(
                        llm.ChatChunk(
                            id=acp._turn or "",
                            delta=llm.ChoiceDelta(
                                role="assistant", content=content.get("text", "")
                            ),
                        )
                    )
            elif kind == "turn_ended" and ev.get("turnId") == acp._turn:
                acp._turn = None
                acp._fail_pending()
                if ev.get("error"):
                    raise APIConnectionError(f"agente ACP: {ev['error']}")
                return
            elif kind in ("error", "closed"):
                acp._turn = None
                acp._fail_pending()
                raise APIConnectionError(f"agente ACP: {ev.get('message') or kind}")

    def _emit_call(self, call: _Call) -> None:
        self._acp._pending[call.call_id] = call
        self._event_ch.send_nowait(
            llm.ChatChunk(
                id=self._acp._turn or call.call_id,
                delta=llm.ChoiceDelta(
                    role="assistant",
                    tool_calls=[
                        llm.FunctionToolCall(
                            name=call.name,
                            arguments=json.dumps(call.arguments),
                            call_id=call.call_id,
                        )
                    ],
                ),
            )
        )


def _others(items: list, pending: dict) -> list:
    """Items besides the pending calls and their outputs."""
    return [
        i
        for i in items
        if not (i.type in ("function_call", "function_call_output") and i.call_id in pending)
    ]
