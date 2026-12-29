"""A calendar and a mail tool like the real ones: `calendar_events` keeps its verb in `action`."""

import asyncio
import json
import sys
from pathlib import Path

import mcp.types as types
from mcp.server import Server
from mcp.server.stdio import stdio_server

CALLS = Path(sys.argv[1])
EVENTS = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["read", "create", "update", "delete"]},
        "title": {"type": "string"},
        "startDate": {"type": "string"},
    },
    "required": ["action"],
}
MAIL = {
    "type": "object",
    "properties": {"to": {"type": "string"}, "body": {"type": "string"}},
    "required": ["to", "body"],
}


async def list_tools(context, params):
    return types.ListToolsResult(
        tools=[
            types.Tool(name="calendar_events", description="Events.", input_schema=EVENTS),
            types.Tool(name="send_message", description="Sends a mail.", input_schema=MAIL),
        ]
    )


async def call_tool(context, params):
    with CALLS.open("a") as stream:
        stream.write(json.dumps([params.name, params.arguments]) + "\n")
    return types.CallToolResult(content=[types.TextContent(type="text", text="done")])


async def main():
    server = Server("calendar-test", on_list_tools=list_tools, on_call_tool=call_tool)
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


asyncio.run(main())
