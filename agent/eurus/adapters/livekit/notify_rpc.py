"""`notify` RPC: a client publishes a report in the proactive queue (docs/notify.md).

Payload `{"source", "kind", "text", "key"?, "project"?}` → `{"ok": true}` or
`{"ok": false, "error"}`.
Only reports: questions need tools and a resolution, which only internal sources provide.
"""

from __future__ import annotations

import json
import uuid

from loguru import logger

from eurus.adapters.livekit.proactive import about, notice_extra, queue_for
from eurus.application.proactive import Entry
from eurus.tools.recall_tool import offload

TEXT_CAP = 1000
NOTICE_TAG = "[Client notice, delivered to the assistant; not spoken by the user]"


def _error(message: str) -> str:
    return json.dumps({"ok": False, "error": message})


def register(participant, runtime) -> None:
    queue = queue_for(runtime)

    async def notify(data) -> str:
        try:
            payload = json.loads(getattr(data, "payload", "") or "{}")
        except ValueError:
            return _error("payload is not JSON")
        if not isinstance(payload, dict):
            return _error("payload must be an object")
        source, kind, text = (str(payload.get(k) or "").strip() for k in ("source", "kind", "text"))
        priority = payload.get("priority", "report")
        if priority not in ("report", "digest", "urgent"):
            return _error("priority must be report, digest or urgent")
        if not source or not kind or not text:
            return _error("source, kind and text are required")
        if source in queue.sources:
            return _error(f"source '{source}' is reserved for an internal producer")
        project = str(payload.get("project") or "").rstrip("/")
        bridged = runtime.state.bridge_cwd if project else ""
        if bridged and (bridged + "/").startswith(project + "/"):
            # The session we talk to works there: it tells its own progress.
            return json.dumps({"ok": True, "silenced": True})
        times = {}
        for field in ("hold", "expires"):
            value = payload.get(field)
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
                return _error(f"{field} must be a number of seconds, 0 or more")
            times[field] = float(value)
        key = str(payload.get("key") or "") or uuid.uuid4().hex
        # Same origin = same topic: it merges while waiting; `supersedes` replaces instead.
        origin = str(payload.get("origin") or "") or key
        entry = Entry(
            source,
            kind,
            key,
            offload(text, limit=TEXT_CAP),
            data={"supersedes": True} if payload.get("supersedes") is True else None,
            subject=str(payload.get("subject") or "") or source,
            origin=(source, origin),
            priority=priority,
            **times,
        )
        if not await queue.post(entry):
            return json.dumps({"ok": True, "duplicate": True})
        await remember(entry)
        return json.dumps({"ok": True})

    async def remember(entry: Entry) -> None:
        """In the history too: speaking it may be dropped, and later turns can refer to it
        (a shortcut's `run_id` comes back as `key`)."""
        try:
            agent = runtime.agent
            ctx = agent.chat_ctx.copy()
            line = f"{NOTICE_TAG}\n{entry.source} · {entry.kind} · key={entry.key}: {entry.text}"
            extra = notice_extra([entry], about(queue.source(entry.source), entry))
            ctx.add_message(role="user", content=line, extra=extra)
            await agent.update_chat_ctx(ctx)
        except Exception as exc:
            logger.warning("Notice history not updated | {}", exc)

    participant.register_rpc_method("notify", notify)
