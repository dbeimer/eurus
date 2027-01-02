from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import secrets
import time
from collections import deque
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import httpx2
from aiohttp import web
from livekit.agents import APIConnectionError, APITimeoutError, llm
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS, NOT_GIVEN, APIConnectOptions
from loguru import logger

from eurus.adapters.livekit.tool_server import schema_of
from eurus.adapters.mcp.oauth import OAuthNeedsLogin
from eurus.agent.tool_search import ATTACHED, calls_open, indexed
from eurus.application.doing import doing
from eurus.code_agents import client as acp_client
from eurus.config.paths import ACP_LLM_PATH, ACP_SKILLS_DIR
from eurus.config.reasoning import resolve, thinking_off
from eurus.tools.skills_tool import link_skills

SESSION = "eurus-llm"
MCP_NAME = "eurus-llm"
SUB = "llm"
WORK_TIMEOUT = 120.0  # for the first sign of a turn of a routine that works
BUSY_WAIT = 10.0  # seconds for a cancelled turn to close before the new prompt
RELAYED = ("accept", "content-type", "last-event-id", "mcp-protocol-version", "mcp-session-id")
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
    def __init__(self, on_call) -> None:
        self._tools: dict[str, Any] = {}
        self._listed = "[]"  # the `tools/list` the agent was last told about
        self._streams: set[asyncio.Queue] = set()  # open GET streams (server → agent)
        self._on_call = on_call
        # (names) -> the ones the agent keeps loaded; it finds the others with its own tool
        # search (Claude Code's `ToolSearch`). None: all of them.
        self.eager = None
        self.relays: dict[str, tuple] = {}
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
        return self._entry(MCP_NAME, self.url)

    def _entry(self, name: str, url: str) -> dict:
        auth = {"name": "Authorization", "value": f"Bearer {self.token}"}
        return {"type": "http", "name": name, "url": url, "headers": [auth]}

    def entries(self, servers: dict[str, tuple]) -> list[dict]:

        def pairs(values: dict) -> list[dict]:
            return [{"name": k, "value": v} for k, v in values.items()]

        self.relays = {i: s for i, s in servers.items() if s[1] is not None}
        out = [self.entry]
        for name, (config, auth) in servers.items():
            if auth is not None:
                out.append(self._entry(name, self.url.replace("/mcp", f"/relay/{name}")))
            elif config.transport == "stdio":
                stdio = {"command": config.command, "args": list(config.args)}
                out.append({"name": name, **stdio, "env": pairs(config.env)})
            else:
                http = {"type": "http", "url": config.url}
                out.append({"name": name, **http, "headers": pairs(config.headers)})
        return out

    async def start(self) -> None:
        if self._runner is not None:
            return
        app = web.Application()
        app.router.add_post("/mcp", self._post)
        app.router.add_get("/mcp", self._get)
        app.router.add_route("*", "/relay/{id}", self._relay)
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

    async def _relay(self, request: web.Request) -> web.StreamResponse:
        if not self._authorized(request):
            return web.Response(status=401)
        config, auth = self.relays.get(request.match_info["id"], (None, None))
        if config is None:
            return web.Response(status=404)
        headers = {k: v for k, v in request.headers.items() if k.lower() in RELAYED}
        timeout = httpx2.Timeout(config.connect_timeout_seconds, read=None)
        out = None
        try:
            async with (
                httpx2.AsyncClient(auth=auth, timeout=timeout) as client,
                client.stream(
                    request.method,
                    config.url,
                    headers={**config.headers, **headers},
                    content=await request.read(),
                ) as answer,
            ):
                back = {k: v for k, v in answer.headers.items() if k.lower() in RELAYED}
                out = web.StreamResponse(status=answer.status_code, headers=back)
                await out.prepare(request)
                async for chunk in answer.aiter_bytes():
                    await out.write(chunk)
        except ConnectionError:
            pass
        except (httpx2.HTTPError, OAuthNeedsLogin) as exc:
            logger.warning("ACP LLM | relay {} | {}", config.id, type(exc).__name__)
            if out is None or not out.prepared:
                return web.Response(status=502, text="needs the user to sign in, or unreachable")
        return out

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
                "capabilities": {"tools": {"listChanged": True}},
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
            output, is_error, *attached = await call.reply
            content = [{"type": "text", "text": output}, *attached]
            return {"content": content, "isError": is_error}
        raise LookupError(f"unknown method: {method}")

    def _list(self) -> list[dict]:
        schemas = [schema_of(t) for t in self._tools.values()]
        keep = self.eager(set(self._tools)) if self.eager else None
        return [
            {
                "name": s["name"],
                "description": s["description"],
                "inputSchema": s["parameters"],
                **(
                    {"_meta": {"anthropic/alwaysLoad": True}}
                    if keep is None or s["name"] in keep
                    else {}
                ),
            }
            for s in schemas
        ]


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


def _images(item) -> list[llm.ImageContent]:
    if item.type != "message":
        return []
    return [c for c in item.content if isinstance(c, llm.ImageContent)]


def _image_block(image: llm.ImageContent) -> dict:
    raw = llm.utils.serialize_image(image)
    data = base64.b64encode(raw.data_bytes or b"").decode()
    return {"type": "image", "data": data, "mimeType": raw.mime_type}


def _content(parts: list, sep: str, sees: bool = True) -> str | list[dict]:
    if not sees:
        blind = "[Sistema] Hay una imagen que no puedes ver: díselo al usuario si hace falta."
        parts = [p if isinstance(p, str) else blind for p in parts]
    blocks, text = [], []
    for p in [*parts, None]:
        if isinstance(p, str):
            text.append(p)
            continue
        if text:
            blocks.append({"type": "text", "text": sep.join(text)})
            text = []
        if p is not None:
            blocks.append(_image_block(p))
    if len(blocks) == 1 and blocks[0]["type"] == "text":
        return blocks[0]["text"]
    return blocks or ""


# The agent's own tools (Bash, edits) never pass through Eurus's history: what it did with them
# is kept apart, one line each, and handed back on a clean start. Reading leaves no line.
ACTS = frozenset({"execute", "edit", "delete", "move"})  # ACP tool kinds that change something
# ponytail: every Bash command comes as `execute`; the plain lookups are told by their first word.
# A lookup inside a longer command still leaves a line: a model that classifies, if this is noise.
LOOKS = frozenset("ls cat date grep rg find head tail pwd wc which stat file tree echo".split())
DONE_MAX = 20  # ponytail: the last ones, kept across conversations; they say what is already done
DONE_CHARS = 200
DONE_NOTE = (
    "Lo que ya hiciste con tus herramientas propias (no está en la conversación). "
    "Ya está hecho: no lo repitas."
)


def done_line(update: dict, now: float | None = None) -> str | None:
    """`HH:MM title` for a tool call of the agent that changed something, else None. `update`
    is the call with its later `tool_call_update`s merged: a command starts as a placeholder
    title and gets the real one, and its `rawInput`, once the agent has written it."""
    command = (update.get("rawInput") or {}).get("command")
    title = " ".join(str(command or update.get("title") or "").split())
    if update.get("kind") not in ACTS or title in ("", "Terminal"):
        return None
    if title.split()[0].strip("`") in LOOKS:
        return None
    at = time.strftime("%H:%M", time.localtime(now))
    return f"{at} {title[:DONE_CHARS]}"


def _phrase(call: dict) -> str:
    """What the agent's own tool call (`call`, merged like for `done_line`) is doing."""
    raw = call.get("rawInput") or {}
    path = next((p["path"] for p in call.get("locations") or [] if p.get("path")), "")
    path = path or raw.get("file_path") or raw.get("path") or ""
    return doing(str(call.get("kind") or ""), str(call.get("title") or ""), str(path))


def full_prompt(
    items: list, sees: bool = True, state: str = "", done: list[str] | None = None
) -> str | list[dict]:
    """Clean start: the instructions, the whole conversation, what the agent already did with
    its own tools and how things are now."""
    head = [i for i in items if i.type == "message" and i.role in ("system", "developer")]
    rest = []
    for i in items:
        if i not in head:
            rest += [line] if (line := _line(i)) else []
            rest += _images(i)
    parts = []
    if head:
        parts += ["<instrucciones>", "\n\n".join(_text(i) for i in head), "</instrucciones>\n"]
    if rest:
        parts += ["<conversacion>", *rest, "</conversacion>\n"]
    if done:
        parts += ["<ya_hecho>", DONE_NOTE, *done, "</ya_hecho>\n"]
    if state:
        parts += ["<estado_actual>", state, "</estado_actual>\n"]
    return _content([*parts, "Responde al último mensaje del usuario."], "\n", sees)


def new_items(items: list, delivered: set[str]) -> list:
    out = []
    for i in items:
        if i.type == "message" and i.role == "user" and (_text(i) or _images(i)):
            out += [_text(i)] if _text(i) else []
            out += _images(i)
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
        effort: str | None = None,
        max_tokens: int | None = None,
        verbosity: str | None = None,
        timeout: float = 30.0,
        client=None,
        session: str = SESSION,
        mark_path: Path = ACP_LLM_PATH,
        skills_dir: Path = ACP_SKILLS_DIR,
        routine: dict | None = None,
    ) -> None:
        """`routine`: what the host opens its session with (`routine`, its id, `title`, `cwd`,
        `level`, `mcpOff`); it stays open for the user."""
        super().__init__()
        self._profile, self._model, self._timeout = profile, model, timeout
        effort = resolve(model, effort)
        self._effort = "low" if effort == "none" else effort
        self._effort_on: str | None = None
        tuning = {
            "thinking": thinking_off(model) if effort == "none" else None,
            "maxTokens": max_tokens,
            "verbosity": verbosity,
        }
        self._tuning = {k: v for k, v in tuning.items() if v}
        self._client, self._mark_path, self._session = client, mark_path, session
        self._mark = _load_mark(mark_path)
        self._bridge = McpBridge(self._on_mcp_call)
        self._skills_dir, self._routine = skills_dir, routine
        self.mcp = None
        self.state = None
        self.live_state = None  # () -> str: open sessions and questions, for a clean session
        self.live_changes = None  # () -> str: which parts of the live state changed, if any
        self.eager_tools = None  # (names) -> the ones to keep loaded (`McpBridge.eager`)
        self._bridge.eager = lambda names: self.eager_tools(names) if self.eager_tools else None
        self._servers: list[dict] = []
        self._inbox: deque[dict] = deque()
        self._wake = asyncio.Event()
        self._pending: dict[str, _Call] = {}  # MCP calls LiveKit runs, by call_id
        self._delivered: set[str] = set()  # outputs the agent got through MCP
        # Item ids the agent session already has. A preemptive or cancelled turn's user message
        # never lands in the history (LiveKit makes a new one), so the newest of these anchors
        # the next diff instead of resetting the session.
        # ponytail: grows with the conversation; trim if a call ever lasts thousands of items.
        self._seen: set[str] = set()
        self._indexed: set[str] = set()  # told items the agent session has only as a line
        self._done: deque[str] = deque(maxlen=DONE_MAX)  # what its own tools changed
        self._own: dict[str, dict] = {}  # this turn's own tool calls, by id, as last updated
        self._last = ""  # the id of the one whose phrase `state.doing` shows
        self._epoch = 0  # conversation; `forget` starts another
        self._sent_epoch = 0  # the one the agent session holds
        self._turn: str | None = None  # ACP turn in progress
        self._attached = False
        self._sees = True
        self._listening = False
        self._lock = asyncio.Lock()
        self._unused = False  # opened by `warm` and nothing sent yet: the first turn is fresh

    @property
    def model(self) -> str:
        return self._model or self._profile

    @property
    def provider(self) -> str:
        return "acp"

    @property
    def session(self) -> str:
        """Its id in the host."""
        return self._session

    @property
    def profile(self) -> str:
        return self._profile

    @property
    def conversation(self) -> str:
        """The agent's own id of the conversation it holds; empty until the first turn."""
        return self._mark.get("sessionId") or ""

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
        if (self._routine or {}).get("level", "read") != "read":
            # It may have changed things already: the same turn is never sent twice.
            conn_options = replace(conn_options, timeout=WORK_TIMEOUT, max_retry=0)
        return AcpLLMStream(self, chat_ctx=chat_ctx, tools=tools or [], conn_options=conn_options)

    async def aclose(self) -> None:
        self._fail_pending()
        await self._bridge.close()
        if self._listening:
            with contextlib.suppress(ValueError):
                self._core().listeners.remove(self._on_event)
            with contextlib.suppress(ValueError):
                self._core().on_connect.remove(self._reattach)
        await super().aclose()

    async def end(self) -> None:
        """Closes the agent session too, for one that is not worth resuming. A routine's stays
        for the user until its next run."""
        if self._listening and self._routine is not None:
            if self._turn is not None:  # cut by its time: it does not go on by itself
                await self._call("cancel", id=self._session)
            await self._call("detach", id=self._session, sub=SUB)
        elif self._listening:
            await self._call("end", id=self._session)
        self._mark_path.unlink(missing_ok=True)

    def forget(self) -> None:
        """Another conversation (reset) or a rewritten one (compact): the next turn opens a clean
        agent session with the history as it is then. The instructions keep their id across
        conversations, so `_since` alone would take it for the same one."""
        self._epoch += 1
        if self._mark:
            self._save(lastItemId=None)

    # ── plumbing ─────────────────────────────────────────────────────────────

    def _core(self):
        if self._client is None:
            self._client = acp_client.get()
        return self._client

    def _push(self, ev: dict) -> None:
        self._inbox.append(ev)
        self._wake.set()

    def _on_event(self, msg: dict) -> None:
        if msg.get("id") == self._session and msg.get("sub") == SUB:
            if msg.get("ev") in ("error", "closed"):
                self._attached = False
            self._measure(msg.get("update") or {})
            self._push(msg)

    def _measure(self, update: dict) -> None:
        if self.state is None or update.get("sessionUpdate") != "usage_update":
            return
        used, size = update.get("used"), update.get("size")
        if isinstance(used, int) and isinstance(size, int) and size > 0:
            self.state.context_tokens, self.state.context_window = used, size

    def _say_doing(self, phrase: str) -> None:
        if self.state is not None:
            self.state.doing = phrase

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
        """Opens (or reuses) its session; returns its sessionId and whether it was a brand new
        agent session (nothing to reset)."""
        core = self._core()
        if not self._listening:
            core.listeners.append(self._on_event)
            core.on_connect.append(self._reattach)
            self._listening = True
        await self._bridge.start()
        mark = self._mark
        wanted = {"profile": self._profile, "model": self._model, "tuning": self._tuning}
        if mark and any(mark.get(k) != v for k, v in wanted.items()):
            await self._call("end", id=self._session)
            self._mark = mark = {}
            self._attached = False
        servers = self._bridge.entries(getattr(self.mcp, "direct", None) or {})
        if servers != self._servers:
            self._servers, self._effort_on = servers, None
        if not self._attached:
            self._link_skills()
        args = {
            "id": self._session,
            "llm": True,
            "profile": self._profile,
            "tuning": self._tuning,
            "mcpServers": servers,
            "skills": str(self._skills_dir),
        }
        if self._routine is not None:
            args |= {"kind": "routine", **self._routine}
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
            if "Unknown profile" in str(exc) or "routine_" in str(exc):
                raise APIConnectionError(f"pipeline.acp.profile: {exc}", retryable=False) from exc
            raise APIConnectionError(f"host ACP: {exc}") from exc
        init = out.get("init") or {}
        sid = init.get("sessionId") or ""
        self._sees = (init.get("capabilities") or {}).get("image") is not False
        fresh = not out.get("existed") and not mark.get("sessionId")
        if not out.get("existed"):
            self._attached = False
            self._effort_on = None
        if not self._attached:
            await self._call("attach", id=self._session, sub=SUB)
            self._attached = True
        self._save(**wanted)
        await self._set_effort(sid)
        return sid, fresh

    def _link_skills(self) -> None:
        if self._routine is not None:
            return
        try:
            link_skills(self._skills_dir)
        except OSError as exc:
            logger.warning("ACP LLM | skills no enlazadas | {}", exc)

    async def _set_effort(self, sid: str) -> None:
        if self._effort_on == sid:
            return
        self._effort_on = sid
        for option in ("effort", "reasoning_effort"):
            out = await self._call(
                "set_option", id=self._session, configId=option, value=self._effort
            )
            if not out.get("error"):
                return
        logger.debug("ACP LLM | esfuerzo {} no aplicado: {}", self._effort, out["error"])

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

    @property
    def idle(self) -> bool:
        return not (self._lock.locked() or self._pending or self._turn is not None)

    async def renew(self, items: list) -> None:
        """In a silence: opens the clean agent session that history with a new batch of the
        index needs, so the next turn finds it open. That turn sends the conversation."""
        if not self._seen or indexed(items) <= self._indexed or calls_open(items):
            return
        async with self._lock:
            try:
                await self._open()
                sid = await self._reset()
            except APIConnectionError as exc:
                logger.warning("ACP LLM | sesión limpia no preparada, la abre el turno | {}", exc)
                return
            self._save(sessionId=sid, lastItemId=None)
            self._seen, self._indexed, self._unused = set(), indexed(items), True
            logger.info("ACP LLM | sesión limpia preparada en un silencio")

    async def _reset(self) -> str:
        self._link_skills()
        sid = (await self._call("reset", id=self._session)).get("sessionId")
        sid = sid or self._mark.get("sessionId") or ""
        await self._set_effort(sid)
        return sid

    async def _reattach(self) -> None:
        """The host connection is new. A turn in progress died with the old host (Eurus itself
        may have restarted it, `acp_restart_host`): nobody will end it, so it ends here and the
        next step sends what the agent has not seen, the tool's result included, to the
        reopened session."""
        self._attached = False
        if self._turn is None:
            return
        # ponytail: a dropped socket with the host alive lands here too; its turn is cancelled
        # by the `busy` path of the next prompt. Tell them apart if that ever repeats a reply.
        logger.info("ACP LLM | turno {} cerrado: el host se reinició", self._turn)
        self._turn = None
        self._say_doing("")
        self._fail_pending()
        self._delivered.clear()  # what went in through MCP died with it
        self._push({"ev": "closed", "message": "el host ACP se reinició"})

    def _cancel(self) -> None:
        self._turn = None
        self._say_doing("")
        self._fail_pending()
        task = asyncio.ensure_future(self._call("cancel", id=self._session))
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
        self._epoch = acp._epoch  # its history is of this conversation, however late it runs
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
            working = bool(acp._pending) or calls_open(items)
            try:
                if not await self._continue(items):
                    await self._send(items, working)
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
        acp = self._acp
        if not acp._pending or acp._turn is None:
            return False
        since = acp._since(items) or []
        outputs = {i.call_id: i for i in since if i.type == "function_call_output"}
        answered = set(acp._pending) <= set(outputs)
        others = _others(since, acp._pending)
        attached = [i for i in others if i.type == "message" and (i.extra or {}).get(ATTACHED)]
        if answered and not new_items([i for i in others if i not in attached], acp._delivered):
            blocks = _content(new_items(attached, acp._delivered), "\n")
            if isinstance(blocks, str):
                blocks = [{"type": "text", "text": blocks}] if blocks else []
            for call_id, call in list(acp._pending.items()):
                out = outputs[call_id]
                call.reply.set_result((str(out.output), bool(out.is_error), *blocks))
                blocks = []
                acp._delivered.add(call_id)
            acp._pending.clear()
            return True
        acp._cancel()
        return False

    async def _send(self, items: list, working: bool) -> None:
        acp = self._acp
        sid, fresh = await acp._open()
        fresh, acp._unused = fresh or acp._unused, False
        mark = acp._mark
        same = mark.get("sessionId") == sid and acp._sent_epoch == self._epoch
        since = acp._since(items) if same else None
        told = indexed(items)
        if told - acp._indexed and not working:
            since = None  # the agent cannot drop them: a clean session with the clean history
        if since is None:
            if not fresh:
                sid = await acp._reset() or sid
            state = acp.live_state() if acp.live_state else ""
            content = full_prompt(items, acp._sees, state, list(acp._done))
            acp._seen, acp._delivered, acp._indexed = set(), set(), told
            acp._sent_epoch = self._epoch
            if acp.live_changes:
                acp.live_changes()  # it starts from the present: nothing to tell as changed
        else:
            new = new_items(since, acp._delivered)
            # With the user's turn, never between a tool's answer and the reply to it.
            note = acp.live_changes() if new and not working and acp.live_changes else ""
            content = _content([*new, *([note] if note else [])], "\n\n", acp._sees)
            if not content:
                content = full_prompt(items, acp._sees)
        acp._save(sessionId=sid)
        acp._seen.update(i.id for i in items)
        acp._inbox.clear()  # what was left of an earlier turn or a load replay
        turn = f"llm-{secrets.token_hex(6)}"
        out = await acp._call("prompt", id=acp._session, content=content, turnId=turn, sub=SUB)
        if out.get("error") == "busy":
            # The turn before (a preemptive one the user cut) is still closing in the agent:
            # `cancel` does not wait for it, so wait for its end and send once more.
            await acp._call("cancel", id=acp._session)
            await acp._settle(BUSY_WAIT)
            out = await acp._call("prompt", id=acp._session, content=content, turnId=turn, sub=SUB)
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
            acp = self._acp  # also when the turn is cut: what ran is done all the same
            acp._done.extend(filter(None, map(done_line, acp._own.values())))
            acp._own.clear()
            acp._last = ""
            if acp._turn is None:
                acp._say_doing("")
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
        first, gap = True, False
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
                elif update.get("sessionUpdate") == "tool_call":
                    gap = stats["first_text"] is not None
                if update.get("sessionUpdate") in ("tool_call", "tool_call_update"):
                    call_id = str(update.get("toolCallId"))
                    call = acp._own.setdefault(call_id, {})
                    call.update({k: v for k, v in update.items() if v})
                    if update["sessionUpdate"] == "tool_call":
                        acp._last = call_id
                    # Kept after the tool ends, while the model thinks the next one: no blinking.
                    if call_id == acp._last:
                        acp._say_doing(_phrase(call))
                if (
                    update.get("sessionUpdate") == "agent_message_chunk"
                    and content.get("type") == "text"
                ):
                    stats["first_text"] = stats["first_text"] or time.monotonic()
                    acp._last = ""
                    acp._say_doing("")
                    said = (" " if gap else "") + content.get("text", "")
                    gap = False
                    self._event_ch.send_nowait(
                        llm.ChatChunk(
                            id=acp._turn or "",
                            delta=llm.ChoiceDelta(role="assistant", content=said),
                        )
                    )
            elif kind == "turn_ended" and ev.get("turnId") == acp._turn:
                if t := ev.get("tokens"):
                    # The baseline reads this line (scripts/baseline.py): input excludes cache.
                    logger.info(
                        "ACP usage | turn={} input={} output={} cache_read={} cache_write={}",
                        acp._turn,
                        *(t.get(k, 0) for k in ("input", "output", "cacheRead", "cacheWrite")),
                    )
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
