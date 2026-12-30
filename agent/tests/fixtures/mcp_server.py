"""Local deterministic MCP fixture; never talks to external services."""

import argparse
import asyncio
import json
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import mcp.types as types
from mcp.server import Server
from mcp.server.sse import SseServerTransport
from mcp.server.stdio import stdio_server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from starlette.applications import Starlette
from starlette.responses import Response
from starlette.routing import Mount, Route

parser = argparse.ArgumentParser()
parser.add_argument("--transport", default="stdio")
parser.add_argument("--port", type=int, default=0)
parser.add_argument("--pid-file", required=True)
parser.add_argument("--call-file", required=True)
parser.add_argument("--tools", type=json.loads, default={})
args = parser.parse_args()
Path(args.pid_file).write_text(str(os.getpid()))
print(os.getenv("TOKEN", "sentinel-secret"), file=sys.stderr, flush=True)

SCHEMA = {
    "type": "object",
    "properties": {"text": {"type": "string"}, "delay": {"type": "number", "minimum": 0}},
    "required": ["text"],
    "additionalProperties": False,
}


async def list_tools(context, params):
    if args.tools:
        tools = [
            types.Tool(name=name, description="Local test tool", input_schema=schema)
            for name, schema in args.tools.items()
        ]
        return types.ListToolsResult(tools=tools)

    return types.ListToolsResult(
        tools=[
            types.Tool(
                name=name,
                description="Local test tool",
                input_schema=SCHEMA,
                annotations=types.ToolAnnotations(read_only_hint=True) if name == "echo" else None,
            )
            for name in ("echo", "fail", "disconnect", "media")
        ]
    )


# 1x1 PNG
PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC"


async def call_tool(context, params):
    with Path(args.call_file).open("a") as stream:
        stream.write(params.name + "\n")
    if params.name == "disconnect":
        os._exit(4)
    values = params.arguments or {}
    if params.name in args.tools:
        return types.CallToolResult(
            content=[types.TextContent(type="text", text="done " + json.dumps(values))]
        )
    await asyncio.sleep(values.get("delay", 0))
    if params.name == "fail":
        return types.CallToolResult(
            is_error=True, content=[types.TextContent(type="text", text="sentinel-secret")]
        )
    if params.name == "media":
        return types.CallToolResult(
            content=[types.ImageContent(type="image", data=PNG, mime_type="image/png")]
        )
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=values["text"])],
        structured_content={"echo": values["text"]},
    )


server = Server("eurus-test", on_list_tools=list_tools, on_call_tool=call_tool)


async def run_stdio():
    async with stdio_server() as streams:
        await server.run(*streams, server.create_initialization_options())


if args.transport == "stdio":
    asyncio.run(run_stdio())
else:
    import uvicorn

    manager = StreamableHTTPSessionManager(server)
    sse = SseServerTransport("/messages/")

    @asynccontextmanager
    async def lifespan(app):
        async with manager.run():
            yield

    async def streamable(scope, receive, send):
        await manager.handle_request(scope, receive, send)

    async def handle_sse(request):
        async with sse.connect_sse(request.scope, request.receive, request._send) as streams:
            await server.run(*streams, server.create_initialization_options())
        return Response()

    app = Starlette(
        lifespan=lifespan,
        routes=[
            Mount("/mcp", app=streamable),
            Route("/sse", handle_sse),
            Mount("/messages/", app=sse.handle_post_message),
        ],
    )
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="error")
