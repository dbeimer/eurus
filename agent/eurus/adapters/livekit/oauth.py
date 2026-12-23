"""The app's OAuth tokens for MCP servers, asked over the room (docs/oauth.md)."""

import json

from loguru import logger

from eurus.application.ports import TokenSource


def room_token_source(room) -> TokenSource:
    """`oauthToken` on the desktop client: a current access token or `{ok: False, code}`."""

    async def token(connection: str, refresh: bool) -> dict:
        peers = list(room.remote_participants.values())
        if not peers:
            return {"ok": False, "code": "needs_auth"}
        try:
            raw = await room.local_participant.perform_rpc(
                destination_identity=peers[0].identity,
                method="oauthToken",
                payload=json.dumps({"id": connection, "refresh": refresh}),
                response_timeout=20.0,  # a refresh goes to the authorization server
            )
            reply = json.loads(raw or "{}")
        except Exception as exc:  # an older app or another client (iPhone) without the method
            logger.warning("oauthToken failed | {} | {}", connection, type(exc).__name__)
            return {"ok": False, "code": "error"}
        return reply if isinstance(reply, dict) else {"ok": False, "code": "error"}

    return token
