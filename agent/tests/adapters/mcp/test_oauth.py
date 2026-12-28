"""App OAuth for MCP servers (docs/oauth.md): token from the app, retry after 401, needs_auth."""

import inspect
import json

import httpx2
import pytest
from livekit.agents.llm.mcp import MCPServerHTTP

from eurus.adapters.mcp.manager import MCPManager
from eurus.adapters.mcp.oauth import AppTokenAuth, OAuthHTTP, OAuthNeedsLogin
from eurus.config.mcp import parse_servers, servers_from_client


def _source(replies):
    calls = []

    async def source(connection, refresh):
        calls.append((connection, refresh))
        return replies.pop(0)

    return source, calls


@pytest.mark.asyncio
async def test_token_is_cached_and_a_401_retries_once_renewed():
    source, calls = _source(
        [
            {"ok": True, "access_token": "old", "expires_at": None},
            {"ok": True, "access_token": "new", "expires_at": None},
        ]
    )
    seen = []

    def handler(request):
        seen.append(request.headers["Authorization"])
        return httpx2.Response(401 if len(seen) == 1 else 200)

    auth = AppTokenAuth("linear", source)
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler), auth=auth) as client:
        assert (await client.get("https://mcp.example/mcp")).status_code == 200
        assert (await client.get("https://mcp.example/mcp")).status_code == 200
    assert seen == ["Bearer old", "Bearer new", "Bearer new"]
    assert calls == [("linear", False), ("linear", True)]


@pytest.mark.asyncio
async def test_token_close_to_expiry_is_asked_again():
    import time

    source, calls = _source(
        [
            {"ok": True, "access_token": "a", "expires_at": time.time() + 10},
            {"ok": True, "access_token": "b", "expires_at": time.time() + 3600},
        ]
    )
    auth = AppTokenAuth("x", source)
    assert await auth.current() == "a"
    assert await auth.current() == "b"
    assert len(calls) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("source", [None, "needs_auth", "raises"])
async def test_without_a_sign_in_it_needs_login(source):
    async def needs_auth(*_):
        return {"ok": False, "code": "needs_auth"}

    async def raises(*_):
        raise RuntimeError("no such RPC")

    auth = AppTokenAuth("x", {"needs_auth": needs_auth, "raises": raises}.get(source))
    with pytest.raises(OAuthNeedsLogin):
        await auth.current()


def test_livekit_still_builds_its_client_with_an_auth_argument():
    params = list(inspect.signature(MCPServerHTTP._create_http_client).parameters)
    assert params[:4] == ["self", "headers", "timeout", "auth"]
    auth = AppTokenAuth("x", None)
    server = OAuthHTTP("https://mcp.example/mcp", auth=auth, transport_type="streamable_http")
    assert server._create_http_client()._auth is auth


@pytest.mark.asyncio
async def test_server_without_sign_in_is_needs_auth_and_others_stay_ready():
    (config,) = servers_from_client(
        json.dumps(
            {
                "mcpServers": [
                    {
                        "id": "my-linear",
                        "type": "http",
                        "url": "https://mcp.example/mcp",
                        "auth": "oauth",
                    },
                ]
            }
        )
    )
    assert config.id == "my_linear" and config.oauth == "my-linear"

    async def source(*_):
        return {"ok": False, "code": "needs_auth"}

    built = []
    manager = MCPManager(
        [config], token_source=source, client_factory=lambda *a, **k: built.append(1)
    )
    await manager.start()
    assert manager.status == {"my_linear": "needs_auth"}
    assert built == []  # no transport opened without a token
    await manager.aclose()


def test_oauth_only_from_the_app():
    (plain,) = servers_from_client(
        json.dumps(
            {
                "mcpServers": [
                    {"id": "a", "type": "http", "url": "https://mcp.example/mcp"},
                ]
            }
        )
    )
    assert plain.oauth is None
    with pytest.raises(ValueError, match="se añaden en la app"):
        parse_servers(
            {
                "servers": {
                    "a": {
                        "transport": "streamable_http",
                        "url": "https://mcp.example/mcp",
                        "auth": "oauth",
                    }
                }
            }
        )
