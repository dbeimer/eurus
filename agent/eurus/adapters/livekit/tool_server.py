"""Local HTTP API over Eurus's published tools, one per script run (docs/tool-api.md)."""

import asyncio
import contextlib
import json
import secrets
from collections.abc import Callable
from typing import Any

import jsonschema
from aiohttp import web
from livekit.agents import RunContext, llm
from livekit.agents.llm.tool_context import get_raw_function_info, is_raw_function_tool
from livekit.agents.llm.utils import build_legacy_openai_schema, prepare_function_arguments

from eurus.adapters.observability.logging import logger
from eurus.tools.recall_tool import restore

CALL_TIMEOUT = 120


class _NoSpeech:
    num_steps = 1


class _NoSession:
    _global_run_state = None
    current_agent = None


def schema_of(tool) -> dict:
    """`{name, description, parameters}`: what the model sees of the tool."""
    if is_raw_function_tool(tool):
        raw = get_raw_function_info(tool).raw_schema
        return {
            "name": raw["name"],
            "description": raw.get("description", ""),
            "parameters": raw.get("parameters", {"type": "object", "properties": {}}),
        }
    legacy = build_legacy_openai_schema(tool, internally_tagged=True)
    return {
        "name": legacy["name"],
        "description": legacy.get("description", ""),
        "parameters": legacy.get("parameters", {"type": "object", "properties": {}}),
    }


def _fail(status: int, code: str, detail: str = "") -> web.Response:
    body: dict[str, Any] = {"ok": False, "code": code}
    if detail:
        body["detail"] = detail
    return web.json_response(body, status=status)


class ToolServer:
    """`tools()` gives the tools published to the model now, by name; `exclude` hides some."""

    def __init__(
        self,
        tools: Callable[[], dict[str, Any]],
        exclude=(),
        *,
        session: Callable[[], Any] | None = None,
        bind: Callable[[], Any] | None = None,
        timeout: float = CALL_TIMEOUT,
    ):
        self._tools, self._exclude, self._session = tools, set(exclude), session
        self._bind, self._timeout = bind, timeout
        self.token = secrets.token_urlsafe(32)
        self._runner: web.AppRunner | None = None
        self.url = ""

    # ── lifecycle ────────────────────────────────────────────────────────────

    async def start(self) -> tuple[str, str]:
        app = web.Application(middlewares=[self._auth])
        app.router.add_get("/tools", self._list)
        app.router.add_post("/tools/{name}", self._call)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]  # noqa: SLF001
        self.url = f"http://127.0.0.1:{port}"
        return self.url, self.token

    async def close(self) -> None:
        self.token = ""  # a late request cannot match
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None

    # ── handlers ─────────────────────────────────────────────────────────────

    @web.middleware
    async def _auth(self, request: web.Request, handler):
        header = request.headers.get("Authorization", "")
        if not self.token or not secrets.compare_digest(header, f"Bearer {self.token}"):
            return _fail(401, "unauthorized")
        return await handler(request)

    def exposed(self) -> dict[str, Any]:
        return {n: t for n, t in self._tools().items() if n not in self._exclude}

    async def _list(self, request: web.Request) -> web.Response:
        return web.json_response(
            {"ok": True, "tools": [schema_of(t) for t in self.exposed().values()]}
        )

    async def _call(self, request: web.Request) -> web.Response:
        name = request.match_info["name"]
        if name in self._exclude:
            return _fail(403, "forbidden", name)
        tool = self.exposed().get(name)
        if tool is None:
            return _fail(404, "unknown_tool", name)
        try:
            arguments = await request.json() if request.can_read_body else {}
            if not isinstance(arguments, dict):
                raise ValueError("el cuerpo debe ser un objeto JSON")
            jsonschema.validate(arguments, schema_of(tool)["parameters"])
        except (ValueError, jsonschema.ValidationError) as exc:
            return _fail(400, "invalid_arguments", getattr(exc, "message", str(exc)))
        try:
            result = await asyncio.wait_for(
                invoke_tool(tool, name, arguments, self._session, self._bind), self._timeout
            )
        except TimeoutError:
            return _fail(504, "timeout", name)
        except Exception as exc:
            logger.info("tool api | {} failed: {}", name, exc)
            return _fail(502, "tool_error", str(exc))
        return web.json_response({"ok": True, "result": result})


async def invoke_tool(tool, name: str, arguments: dict, session=None, bind=None) -> str:
    """The same call the model would make, outside a voice turn. The output is the full one
    (D2): `restore` undoes the `offload` the tool applied to its own result."""
    call = llm.FunctionCall(
        call_id=f"api-{secrets.token_hex(4)}", name=name, arguments=json.dumps(arguments)
    )
    with bind() if bind else contextlib.nullcontext():
        return restore(await run_tool(tool, call, session() if session else None))


async def run_tool(tool, call: llm.FunctionCall, session=None) -> str:
    ctx = RunContext(
        session=session if session is not None else _NoSession(),
        speech_handle=_NoSpeech(),
        function_call=call,
    )
    args, kwargs = prepare_function_arguments(fnc=tool, json_arguments=call.arguments, call_ctx=ctx)
    return str(await tool(*args, **kwargs))
