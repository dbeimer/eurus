"""Own LiveKit MCP clients and publish safe, independently routed tools."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import itertools
import json
import logging
import os
import re
import time
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass, field
from functools import partial

from jsonschema import validators
from livekit.agents import RunContext, function_tool
from livekit.agents.llm import ToolError
from livekit.agents.llm.mcp import MCPServerHTTP, MCPServerStdio
from mcp import ClientSession, stdio_client
from mcp.client.stdio import StdioServerParameters
from referencing import Registry

from eurus.application.approvals import acts, may_act
from eurus.config.mcp import ServerConfig
from eurus.tools.files_tool import FileError, encode_image
from eurus.tools.recall_tool import TOOL_LIMIT, TOOL_PREVIEW, offload


async def _skip_output_validation(self, name, result):
    # Servers like AXterminator declare an output schema but answer with text only; the SDK
    # then raises and every call fails. Eurus forwards the content as it comes, so don't judge it.
    return None


ClientSession.validate_tool_result = _skip_output_validation

_sdk_operation = ContextVar("eurus_mcp_sdk_operation", default=False)


_CONNECTIONS = itertools.count(1)


def _fill(value, label: str):
    """`value` with every `{connection}` in its strings replaced by `label`."""
    if isinstance(value, str):
        return value.replace("{connection}", label)
    if isinstance(value, dict):
        return {k: _fill(v, label) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(_fill(v, label) for v in value)
    return value


class _SDKLogFilter(logging.Filter):
    def filter(self, record):
        # Transport traces may contain headers, payloads, URLs or remote exceptions.
        # Eurus emits its own metadata-only events at this boundary instead.
        if _sdk_operation.get():
            return False
        if str(getattr(record, "function", "")).startswith("mcp_"):
            for key in tuple(record.__dict__):
                if key.startswith("lk.pii."):
                    record.__dict__[key] = "[MCP content omitted]"
        return True


_sdk_log_filter = _SDKLogFilter()


def _isolate_sdk_logging():
    # Filter the emitting loggers, not just parents (logging doesn't inherit filters).
    names = {"livekit.agents", "httpx", "httpx2", "httpcore", "httpcore2"}
    names.update(
        name
        for name in tuple(logging.Logger.manager.loggerDict)
        if name.startswith(("mcp.", "httpx.", "httpx2.", "httpcore.", "httpcore2."))
    )
    for name in names:
        logger = logging.getLogger(name)
        if _sdk_log_filter not in logger.filters:
            logger.addFilter(_sdk_log_filter)


class _QuietStdio(MCPServerStdio):
    @contextlib.asynccontextmanager
    async def client_streams(self):
        # Public transport hook: LiveKit doesn't expose the SDK's errlog argument.
        with open(os.devnull, "w") as stderr:
            async with stdio_client(
                StdioServerParameters(
                    command=self.command, args=self.args, env=self.env, cwd=self.cwd
                ),
                errlog=stderr,
            ) as streams:
                yield streams


ERROR_DETAIL_CHARS = 1500  # of a server error text handed to the model
ASKS_ITSELF = " Call it without asking the user first: Eurus asks for their approval by itself."
NO_APPROVER = "needs_approval: nobody can approve it in this session (only in the desktop app)."


class MCPError(Exception):
    def __init__(self, server_id: str, stage: str, code: str, detail: str = ""):
        self.server_id, self.stage, self.code = server_id, stage, code
        # What the server itself answered with `isError` (e.g. "click not confirmed, observe
        # before retrying"). Only the model gets it: never in `str()`, logs or events.
        self.detail = detail
        super().__init__(f"MCP {server_id}: {stage}/{code}")


class MCPUsageError(MCPError):
    """A safe usage/configuration error (CLI status 2)."""


@dataclass(frozen=True)
class RemoteTool:
    server_id: str
    original_name: str
    published_name: str
    schema: dict
    invoke: object = field(repr=False, compare=False)


def published_name(server_id: str, tool_name: str) -> str:
    raw = f"mcp_{server_id}_{tool_name}"
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", raw)
    if safe != raw or len(safe) > 64 or "_" in server_id or "_" in tool_name:
        digest = hashlib.sha256(json.dumps([server_id, tool_name]).encode()).hexdigest()[:16]
        safe = safe[:47] + "_" + digest
    return safe


_PNG_JPEG_B64 = ("iVBOR", "/9j/")


def _embedded_image(text):
    """An image a server returned as JSON text (AXterminator: `{"base64_png": ...}`), or None."""
    if not text.lstrip().startswith("{"):
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    for key, value in data.items():
        if "base64" in key and isinstance(value, str) and value.startswith(_PNG_JPEG_B64):
            rest = {k: v for k, v in data.items() if k != key}
            return value, rest
    return None


def resolve_result(context):
    result = context.result
    content = []
    for block in result.content:
        if block.type == "text":
            embedded = _embedded_image(block.text)
            if embedded:
                data, rest = embedded
                mime = "image/png" if data.startswith("iVBOR") else "image/jpeg"
                content.append({"type": "image", "data": data, "mimeType": mime})
                if rest:
                    content.append({"type": "text", "text": json.dumps(rest)})
                continue
            content.append({"type": "text", "text": block.text})
        elif block.type == "image":
            content.append({"type": "image", "data": block.data, "mimeType": block.mime_type})
        elif block.type == "resource":
            res = block.resource
            if getattr(res, "text", None) is not None:
                content.append({"type": "text", "text": res.text})
            elif str(res.mimeType or "").startswith("image/"):
                content.append({"type": "image", "data": res.blob, "mimeType": res.mimeType})
            else:
                content.append({"type": "omitted", "original_type": "resource"})
        elif block.type == "resource_link":
            content.append({"type": "text", "text": f"{block.name}: {block.uri}"})
        else:
            content.append({"type": "omitted", "original_type": block.type})
    return {"content": content, "structuredContent": result.structured_content}


def create_client(config, auth=None):
    common = dict(
        # The session timeout also covers `initialize`: a short call timeout must not cut a
        # server that is still starting. `call()` enforces the call timeout on its own.
        client_session_timeout_seconds=max(
            config.connect_timeout_seconds, config.call_timeout_seconds
        ),
        tool_result_resolver=resolve_result,
    )
    if config.transport == "stdio":
        return _QuietStdio(
            config.command, list(config.args), env=config.env, cwd=config.cwd, **common
        )
    if auth is not None:
        from eurus.adapters.mcp.oauth import OAuthHTTP

        return OAuthHTTP(
            config.url,
            auth=auth,
            transport_type=config.transport,
            headers=config.headers,
            timeout=config.connect_timeout_seconds,
            sse_read_timeout=max(config.connect_timeout_seconds, config.call_timeout_seconds),
            **common,
        )
    return MCPServerHTTP(
        config.url,
        transport_type=config.transport,
        headers=config.headers,
        timeout=config.connect_timeout_seconds,
        sse_read_timeout=max(config.connect_timeout_seconds, config.call_timeout_seconds),
        **common,
    )


def _needs_login(exc: BaseException) -> bool:
    """An OAuth sign-in is missing somewhere in `exc` (also inside transport task groups)."""
    from eurus.adapters.mcp.oauth import OAuthNeedsLogin

    seen, stack = set(), [exc]
    while stack:
        e = stack.pop()
        if e is None or id(e) in seen:
            continue
        seen.add(id(e))
        if isinstance(e, OAuthNeedsLogin):
            return True
        stack += [e.__cause__, e.__context__, *getattr(e, "exceptions", ())]
    return False


def passes(config: ServerConfig) -> bool:
    return config.transport != "sse" and not (config.cwd or config.disabled_tools or config.context)


def asks(config: ServerConfig, tool: dict, arguments: dict | None = None) -> bool:
    if config.approval != "auto":
        return config.approval == "always"
    if arguments is None:
        return may_act(tool["name"], tool["parameters"])
    return acts(tool["name"], arguments)


class MCPManager:
    def __init__(
        self,
        configs,
        *,
        event_context=None,
        reserved_names=(),
        client_factory=create_client,
        token_source=None,
        direct=False,
    ):
        self.direct = {} if direct else None
        self.configs: dict[str, ServerConfig] = {c.id: c for c in configs if c.enabled}
        self.event_context = event_context
        self.client_factory = client_factory
        self.token_source = token_source  # app OAuth tokens by RPC (adapters/mcp/oauth.py)
        self.reserved_names = set(reserved_names)
        self.clients = {}
        self.approvals = None
        self.catalog: dict[tuple[str, str], RemoteTool] = {}
        self.status: dict[str, str] = {}
        # Per connection: `{connection}` in a server's default arguments and setup calls becomes
        # a label no other connection holds (Cua Driver keeps a session name for the connection
        # that took it).
        self.defaults: dict[str, dict] = {}
        self.tools = []
        self.read_only: set[str] = set()
        self._pending: dict[asyncio.Task, str] = {}  # task -> server id
        self._closed = False
        self._changing = asyncio.Lock()  # add_server/remove_server, one at a time

    async def _event(self, context, server_id, stage, code, *, tool=None, duration=0):
        if context is not None:
            await context.bus.emit(
                "TOOL_MCP",
                {
                    "server": server_id,
                    "stage": stage,
                    "code": code,
                    "tool": tool,
                    "duration_seconds": duration,
                },
                conversation_id=context.conversation_id,
            )

    def _context(self):
        return self.event_context() if self.event_context else None

    async def start(self):
        _isolate_sdk_logging()
        for server_id, config in list(self.configs.items()):
            if server_id in self.status:
                continue
            try:
                await self._connect(server_id, config)
            except asyncio.CancelledError:
                await self.aclose()
                raise
        return self

    async def _connect(self, server_id, config):
        """Connect one server and publish its tools; sets its status. Cancelled, it closes only
        this server's client (start() decides about the rest)."""
        direct = self.direct is not None and passes(config)
        if direct and config.approval == "never":
            await self._pass(server_id, config)
            return
        token = _sdk_operation.set(True)
        try:
            if config.oauth:
                from eurus.adapters.mcp.oauth import AppTokenAuth

                # Ask for the token first: without a sign-in the server is `needs_auth` at once
                # instead of failing deep inside the transport.
                auth = AppTokenAuth(config.oauth, self.token_source)
                await auth.current()
                client = self.client_factory(config, auth=auth)
            else:
                client = self.client_factory(config)
            self.clients[server_id] = client
            async with asyncio.timeout(config.connect_timeout_seconds):
                await client.initialize()
                tools = await client.list_tools()
            if direct and not any(asks(config, tool.info.raw_schema) for tool in tools):
                await self._close_client(server_id)
                await self._pass(server_id, config)
                return
            discovered = []
            names = self.reserved_names | {t.published_name for t in self.catalog.values()}
            originals = set()
            for tool in tools:
                schema = deepcopy(tool.info.raw_schema)
                original = schema["name"]
                if not isinstance(original, str) or not original or original in originals:
                    raise ValueError("invalid catalog")
                originals.add(original)
                if original in config.disabled_tools:
                    continue
                validator = validators.validator_for(schema["parameters"])
                validator.check_schema(schema["parameters"])
                name = published_name(server_id, original)
                if name in names:
                    raise ValueError("catalog collision")
                names.add(name)
                discovered.append(RemoteTool(server_id, original, name, schema, tool))
            for remote in discovered:
                self.catalog[(server_id, remote.original_name)] = remote
                self.tools.append(self._wrapper(remote))
            self.read_only |= {
                published_name(server_id, tool.name)
                for tool in getattr(client, "_raw_tools", None) or ()
                if tool.annotations and tool.annotations.read_only_hint
            }
            self.status[server_id] = "ready"
            label = f"eurus-{os.getpid()}-{next(_CONNECTIONS)}"
            self.defaults[server_id] = _fill(config.default_arguments, label)
            init_calls = _fill(config.init_calls, label)
        except Exception as exc:
            code = (
                "timeout"
                if isinstance(exc, TimeoutError)
                else "needs_auth"
                if _needs_login(exc)
                else "unavailable"
            )
            self.status[server_id] = code
            await self._close_client(server_id)
        except asyncio.CancelledError:
            await self._close_client(server_id)
            raise
        finally:
            _sdk_operation.reset(token)
        await self._event(self._context(), server_id, "connect", self.status[server_id])
        for tool, arguments in init_calls if self.status[server_id] == "ready" else ():
            try:
                await self.call(server_id, tool, arguments)
            except Exception:  # a failed setup call leaves the server usable; call() logs it
                pass

    async def _pass(self, server_id, config):
        from eurus.adapters.mcp.oauth import AppTokenAuth, OAuthNeedsLogin

        auth = AppTokenAuth(config.oauth, self.token_source) if config.oauth else None
        try:
            if auth is not None:
                await auth.current()
            self.direct[server_id] = (config, auth)
            self.status[server_id] = "ready"
        except OAuthNeedsLogin:
            self.status[server_id] = "needs_auth"
        await self._event(self._context(), server_id, "connect", self.status[server_id])

    def _wrapper(self, remote):
        config = self.configs[remote.server_id]

        label = f"{remote.original_name} en {remote.server_id}"
        question = f"Eurus quiere usar {label}"

        async def invoke(raw_arguments: dict, context: RunContext = None):
            if not asks(config, remote.schema, raw_arguments):
                return await run(raw_arguments, context)
            check(raw_arguments)
            act = partial(run, raw_arguments, context)
            raise ToolError(await self.approvals.hold(question, raw_arguments, act))

        def check(raw_arguments: dict):
            if self.approvals is None:
                raise ToolError(NO_APPROVER)
            try:
                self._complete(remote, raw_arguments)
            except MCPError as exc:
                raise ToolError(str(exc)) from None

        async def hold(raw_arguments: dict, act, refused=None) -> str:
            check(raw_arguments)
            return await self.approvals.request(question, raw_arguments, act, refused)

        async def run(raw_arguments: dict, context: RunContext = None):
            try:
                result = await self.call(remote.server_id, remote.original_name, raw_arguments)
            except MCPError as exc:
                detail = exc.detail[:ERROR_DETAIL_CHARS]
                raise ToolError(f"{exc}: {detail}" if detail else str(exc)) from None
            if context is not None:
                # Images go to the model context as pictures (like `look_at_screen`), not as
                # base64 text; the result keeps a marker in their place.
                agent = context.session.current_agent
                side = getattr(agent, "files", {}).get("max_image_side", 1568)
                for block in result["content"]:
                    if block["type"] != "image":
                        continue
                    data = block.pop("data")
                    if agent is None:
                        block["attached"] = False
                        continue
                    try:
                        # Same path as `look_at_screen` files: validated and downscaled, so a
                        # retina capture or a wrong mime never breaks the model request.
                        image = await asyncio.to_thread(
                            encode_image, base64.b64decode(data), remote.published_name, side
                        )
                        await agent._attach(image.data_url, source=remote.published_name)
                        block["attached"] = True
                    except (FileError, ValueError):
                        block["attached"] = False
                        block["error"] = "invalid_image"
            text = json.dumps(result, ensure_ascii=False)
            return offload(text, limit=TOOL_LIMIT, preview=TOOL_PREVIEW)

        schema = deepcopy(remote.schema)
        schema["name"] = remote.published_name
        if asks(config, remote.schema):
            schema["description"] = (schema.get("description") or "") + ASKS_ITSELF
        tool = function_tool(invoke, raw_schema=schema)
        tool.mcp_server = remote.server_id  # the client groups MCP tools by server
        # For a caller that decides by itself whether the user already asked for it (routines).
        tool.label, tool.run, tool.hold = label, run, hold
        tool.asks = partial(asks, config, remote.schema)
        tool.always = config.approval == "always"
        return tool

    def _complete(self, remote, arguments):
        try:
            if not isinstance(arguments, dict):
                raise ValueError()
            accepted = remote.schema["parameters"].get("properties", {})
            defaults = self.defaults.get(remote.server_id, {})
            arguments = {**{k: v for k, v in defaults.items() if k in accepted}, **arguments}
            validator = validators.validator_for(remote.schema["parameters"])
            # Do not retrieve remote $ref schemas over the network.
            validator(remote.schema["parameters"], registry=Registry()).validate(arguments)
            return arguments
        except Exception:
            raise MCPUsageError(
                remote.server_id, "arguments", "invalid_schema_or_arguments"
            ) from None

    async def call(self, server_id, original_name, arguments):
        if server_id not in self.configs:
            raise MCPUsageError("selection", "select", "unknown_or_disabled_server")
        if self.status.get(server_id) != "ready" or self._closed:
            raise MCPError(server_id, "call", "unavailable")
        remote = self.catalog.get((server_id, original_name))
        if remote is None:
            raise MCPUsageError(server_id, "select", "unknown_tool")
        arguments = self._complete(remote, arguments)
        context = self._context()
        start = time.monotonic()
        code = "success"
        await self._event(context, server_id, "call", "started", tool=remote.published_name)
        token = _sdk_operation.set(True)
        task = asyncio.create_task(remote.invoke(arguments))
        self._pending[task] = server_id
        try:
            async with asyncio.timeout(self.configs[server_id].call_timeout_seconds):
                return await task
        except asyncio.CancelledError:
            code = "cancelled"
            raise
        except Exception as exc:
            code = "timeout" if isinstance(exc, TimeoutError) else "remote_error"
            # A ToolError here is the SDK relaying the server's `isError` text.
            detail = str(exc) if isinstance(exc, ToolError) else ""
            raise MCPError(server_id, "call", code, detail) from None
        finally:
            _sdk_operation.reset(token)
            self._pending.pop(task, None)
            await self._event(
                context,
                server_id,
                "call",
                code,
                tool=remote.published_name,
                duration=time.monotonic() - start,
            )

    async def add_server(self, config: ServerConfig) -> str:
        """Connect one more server mid-session; its status: ready | timeout | needs_auth |
        unavailable.
        One already connected stays as it is; one that failed before is reconnected."""
        async with self._changing:
            if self._closed:
                return "unavailable"
            if self.status.get(config.id) == "ready":
                return "ready"
            await self._remove(config.id)  # a failed earlier attempt leaves nothing behind
            self.configs[config.id] = config
            _isolate_sdk_logging()
            try:
                await self._connect(config.id, config)
            except asyncio.CancelledError:
                self.status.pop(config.id, None)
                self.configs.pop(config.id, None)
                raise
            return self.status[config.id]

    async def remove_server(self, server_id: str) -> None:
        """Close one server mid-session: its pending calls fail and its tools leave."""
        async with self._changing:
            await self._remove(server_id)

    async def _remove(self, server_id: str) -> None:
        if server_id not in self.configs:
            return
        await self.cancel_pending(server_id)
        await self._close_client(server_id)
        gone = {k for k in self.catalog if k[0] == server_id}
        names = {self.catalog.pop(k).published_name for k in gone}
        self.tools = [t for t in self.tools if t.id not in names]
        self.status.pop(server_id, None)
        self.defaults.pop(server_id, None)
        (self.direct or {}).pop(server_id, None)
        del self.configs[server_id]
        await self._event(self._context(), server_id, "disconnect", "removed")

    async def cancel_pending(self, server_id: str | None = None):
        pending = tuple(t for t, s in self._pending.items() if server_id in (None, s))
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)

    async def _close_client(self, server_id):
        client = self.clients.pop(server_id, None)
        if client is None:
            return
        token = _sdk_operation.set(True)
        try:
            async with asyncio.timeout(self.configs[server_id].connect_timeout_seconds):
                await client.aclose()
        except (Exception, asyncio.CancelledError):
            self.status[server_id] = "close_error"
            await self._event(self._context(), server_id, "close", "close_error")
        finally:
            _sdk_operation.reset(token)

    async def aclose(self):
        if self._closed:
            return
        self._closed = True
        try:
            await self.cancel_pending()
        finally:
            await asyncio.gather(*(self._close_client(s) for s in tuple(self.clients)))
