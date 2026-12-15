"""Small local MCP server for trying Eurus without external credentials."""

from mcp.server import MCPServer

server = MCPServer("eurus-example")


@server.tool()
def echo(text: str) -> dict[str, str]:
    """Return the supplied text, without external side effects."""
    return {"echo": text}


if __name__ == "__main__":
    server.run()
