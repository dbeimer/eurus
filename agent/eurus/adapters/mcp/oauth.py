"""MCP servers with the app's OAuth (docs/oauth.md): the app owns the sign-in and the tokens;
Eurus asks it for a current access token when it uses the server and keeps it only in memory."""

import time

import httpx2
from livekit.agents.llm.mcp import MCPServerHTTP

from eurus.application.ports import TokenSource

RENEW_BEFORE_SECONDS = 60


class OAuthNeedsLogin(Exception):
    """The app has no usable sign-in for this connection: the user has to connect it."""


class AppTokenAuth(httpx2.Auth):
    """`Authorization: Bearer` with the app's token; after a 401, one retry with a renewed one."""

    def __init__(self, connection: str, source: TokenSource | None):
        self.connection = connection
        self.source = source
        self._token: str | None = None
        self._expires_at: float | None = None

    async def current(self, refresh: bool = False) -> str:
        fresh = self._token and (
            self._expires_at is None or self._expires_at - time.time() > RENEW_BEFORE_SECONDS
        )
        if fresh and not refresh:
            return self._token
        if self.source is None:  # console without the app: nobody holds the tokens
            raise OAuthNeedsLogin(self.connection)
        try:
            reply = await self.source(self.connection, refresh)
        except Exception as exc:  # the app is gone or too old to answer
            raise OAuthNeedsLogin(self.connection) from exc
        token = reply.get("access_token") if isinstance(reply, dict) else None
        if not reply.get("ok") or not isinstance(token, str) or not token:
            self._token = None
            raise OAuthNeedsLogin(self.connection)
        expires = reply.get("expires_at")
        self._token = token
        self._expires_at = float(expires) if isinstance(expires, (int, float)) else None
        return token

    async def async_auth_flow(self, request):
        request.headers["Authorization"] = f"Bearer {await self.current()}"
        response = yield request
        if response.status_code == 401:
            request.headers["Authorization"] = f"Bearer {await self.current(refresh=True)}"
            yield request


class OAuthHTTP(MCPServerHTTP):
    """LiveKit's HTTP MCP client with an `httpx2.Auth`: LiveKit builds its client in
    `_create_http_client(headers, timeout, auth)` but takes no auth from outside
    (contract test: tests/adapters/mcp/test_oauth.py)."""

    def __init__(self, *args, auth: httpx2.Auth, **kwargs):
        super().__init__(*args, **kwargs)
        self._oauth = auth

    def _create_http_client(self, headers=None, timeout=None, auth=None):
        return super()._create_http_client(headers, timeout, auth or self._oauth)
