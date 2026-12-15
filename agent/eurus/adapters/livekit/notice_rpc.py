"""`noticeOpened` RPC: the user clicked a desktop notification; Eurus learns which notice
(docs/notifications.md). Adds one line to the chat context and never speaks."""

from __future__ import annotations

import json

from loguru import logger


def _result(ok: bool, error: str = "") -> str:
    return json.dumps({"ok": ok, "error": error} if error else {"ok": ok})


def register(participant, runtime) -> None:
    async def notice_opened(data) -> str:
        try:
            payload = json.loads(getattr(data, "payload", "") or "{}")
        except ValueError:
            return _result(False, "payload is not JSON")
        if not isinstance(payload, dict):
            return _result(False, "payload must be an object")
        source, key = (str(payload.get(k) or "").strip() for k in ("source", "key"))
        if not source or not key:
            return _result(False, "source and key are required")
        kind, ref = payload.get("kind") or "notice", payload.get("ref")
        where = f" (sesión {ref})" if ref else ""
        text = payload.get("text")
        said = f': "{text}"' if text else ""
        line = (
            f"El usuario abrió la notificación del aviso {kind} de {source}{where}{said}. "
            "Si pregunta sin más contexto, se refiere a esto."
        )
        try:
            agent = runtime.agent
            ctx = agent.chat_ctx.copy()
            ctx.add_message(role="user", content=line)
            await agent.update_chat_ctx(ctx)
        except Exception as exc:
            logger.warning("noticeOpened not stored | {}", exc)
            return _result(False, "could not update the conversation")
        logger.info("noticeOpened | key={}", key)
        return _result(True)

    participant.register_rpc_method("noticeOpened", notice_opened)
