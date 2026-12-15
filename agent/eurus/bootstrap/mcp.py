"""MCP composition shared by diagnostics and the conversation runtime; no voice imports."""

from contextlib import asynccontextmanager

from eurus.adapters.mcp.manager import MCPError, MCPManager, MCPUsageError


@asynccontextmanager
async def open_mcp(configs, **options):
    manager = MCPManager(configs, **options)
    try:
        await manager.start()
        yield manager
    finally:
        await manager.aclose()


async def diagnose(settings, *, action, server_id=None, tool_name=None, arguments=None):
    configs = settings.mcp_servers
    if server_id is not None:
        configs = tuple(c for c in configs if c.id == server_id and c.enabled)
        if not configs:
            raise MCPUsageError("selection", "select", "unknown_or_disabled_server")
    result = {}
    code = 0
    async with open_mcp(configs) as manager:
        if action == "call":
            try:
                result["result"] = await manager.call(server_id, tool_name, arguments)
            except MCPUsageError:
                raise
            except MCPError as exc:
                result["error"] = str(exc)
                code = 1
        result["servers"] = [
            {
                "id": key,
                "status": status,
                "tools": [
                    {
                        "name": remote.original_name,
                        "description": remote.schema.get("description") or "",
                        "schema": remote.schema["parameters"],
                    }
                    for remote in manager.catalog.values()
                    if remote.server_id == key
                ],
            }
            for key, status in manager.status.items()
        ]
    for entry in result["servers"]:
        entry["status"] = manager.status[entry["id"]]
        if entry["status"] != "ready":
            code = 1
    return code, result
