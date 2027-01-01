"""Clients watching the core's code-agent sessions over LiveKit (contract: docs/acp.md).

The sessions live in the core; this call's agent answers the session RPCs of the clients in its
room and writes each open session as JSON lines into a text stream `acp/<id>` addressed to the
viewer that opened it: first the replay and the pending requests, then live. The desktop talks
to the core directly, so only clients that used these RPCs get the agent→client calls.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from itertools import filterfalse

from loguru import logger

from eurus.code_agents import ops

METHODS = (
    "acpSessions",
    "acpOpen",
    "acpClose",
    "acpPrompt",
    "acpCancel",
    "acpCreate",
    "acpEnd",
    "acpRespond",
    "acpRequests",
    "acpOlder",
)
TEXT_CAP = 4096  # oldText/newText in RPC payloads (LiveKit RPC payloads are small)
OPEN_KEYS = ("cwd", "profile", "model", "mode", "isolate", "message")
PAGE = 40  # messages per history page
CHUNKS = ("user_message_chunk", "agent_message_chunk", "agent_thought_chunk")


def messages(replay: list[dict]) -> list[list[dict]]:
    """The replay cut into messages the way the iPhone draws them: a chunk of another kind, a
    tool call or a write starts one; the rest (tool_call_update, plan, …) rides along."""
    out: list[list[dict]] = []
    last = None
    for update in replay:
        kind = update.get("sessionUpdate")
        if kind in ("tool_call", "fs_write") or (kind in CHUNKS and kind != last) or not out:
            out.append([])
        if kind in CHUNKS or kind in ("tool_call", "fs_write"):
            last = kind
        out[-1].append(update)
    return out


def question(request: dict) -> bool:
    """The iPhone takes every request for a permission: questions are not relayed yet."""
    return request.get("kind") == "question"


def trimmed(request: dict) -> dict:
    out = dict(request)
    for key in ("oldText", "newText"):
        text = out.get(key)
        if isinstance(text, str) and len(text) > TEXT_CAP:
            out[key] = text[:TEXT_CAP] + "\n…"
            out["truncated"] = True
    return out


class _Viewer:
    """One `(session, participant)` stream; lines go out in order through a queue. Live
    events wait in `held` until the replay is queued."""

    def __init__(self, participant, sid: str, caller: str) -> None:
        self.sid, self.caller = sid, caller
        self.live = False
        self.held: list[dict] = []
        self.history: list[list[dict]] = []  # the replay by message; pages come from here
        self.queue: asyncio.Queue[str | None] = asyncio.Queue()
        self.task = asyncio.create_task(self._pump(participant))

    async def _pump(self, participant) -> None:
        writer = await participant.stream_text(
            destination_identities=[self.caller], topic=f"acp/{self.sid}"
        )
        try:
            while (line := await self.queue.get()) is not None:
                await writer.write(line + "\n")
        finally:
            with contextlib.suppress(Exception):
                await writer.aclose()

    def send(self, event: dict) -> None:
        self.queue.put_nowait(json.dumps(event, ensure_ascii=False))

    def event(self, event: dict) -> None:
        if self.live:
            self.send(event)
        else:
            self.held.append(event)

    def go_live(self) -> None:
        self.send({"ev": "live"})
        self.live = True
        for event in self.held:
            self.send(event)
        self.held.clear()

    def close(self) -> None:
        self.queue.put_nowait(None)


class AcpRelay:
    def __init__(self, room, core) -> None:
        self.room, self.core = room, core
        self.viewers: dict[tuple[str, str], _Viewer] = {}
        self.clients: set[str] = set()  # participants that used the session RPCs
        self._changed: asyncio.Task | None = None
        self._dirty = False
        core.listeners.append(self._on_event)

    def register(self) -> None:
        participant = self.room.local_participant
        for method in METHODS:
            participant.register_rpc_method(method, self._handler(method))
        self.room.on("participant_disconnected", lambda p: self.forget(p.identity))
        self.core.keep_alive()

    def _handler(self, method: str):
        async def handle(data) -> str:
            try:
                args = json.loads(data.payload or "{}")
                reply = await self._dispatch(method, args, data.caller_identity)
            except Exception as e:  # every failure goes back as {"error"}
                reply = {"error": str(e)}
            return json.dumps(reply, ensure_ascii=False)

        return handle

    async def _dispatch(self, method: str, args: dict, caller: str) -> dict:
        self.clients.add(caller)
        sid = str(args.get("id") or "")
        if method == "acpSessions":
            return {"sessions": await ops.work_sessions(self.core)}
        if method == "acpRequests":
            requests = (await self.core.call("requests")).get("requests") or []
            return {"requests": [trimmed(r) for r in requests if not question(r)]}
        if method == "acpCreate":
            open_args = {k: args[k] for k in OPEN_KEYS if args.get(k) not in (None, "")}
            return await self.core.call("open", timeout=120, **open_args)
        if method == "acpRespond":
            keys = ("request", "option", "accepted", "content")
            return await self.core.call("respond", **{k: args[k] for k in keys if k in args})
        if not sid:
            raise ValueError("id required")
        if method == "acpOpen":
            return await self._open(sid, caller)
        if method == "acpOlder":
            return self._older(sid, caller, int(args.get("before") or 0))
        if method == "acpClose":
            await self._detach(sid, caller)
            return {"ok": True}
        if method == "acpPrompt":
            return await self.core.call(
                "prompt", id=sid, content=str(args.get("text") or ""), sub=caller
            )
        if method == "acpCancel":
            return await self.core.call("cancel", id=sid)
        if method == "acpEnd":
            return await self.core.call("end", id=sid)
        raise ValueError(f"Unknown method {method}")

    async def _open(self, sid: str, caller: str) -> dict:
        await self._detach(sid, caller)  # reopening restarts the stream (replay again)
        viewer = _Viewer(self.room.local_participant, sid, caller)
        self.viewers[(sid, caller)] = viewer
        try:
            state = await self.core.call("attach", id=sid, sub=caller)
        except Exception:
            await self._detach(sid, caller)
            raise
        viewer.history = messages(state.get("replay") or [])
        start = max(0, len(viewer.history) - PAGE)  # only the last page now, the rest on demand
        for message in viewer.history[start:]:
            for update in message:
                viewer.send({"ev": "update", "update": update, "replay": True})
        for request in filterfalse(question, state.get("requests") or []):
            viewer.send({"ev": "request", "request": request})
        viewer.go_live()
        return {k: state.get(k) for k in ("session", "init", "busy", "title")} | {"older": start}

    def _older(self, sid: str, caller: str, before: int) -> dict:
        """The page of messages before `before`, as one `older` line on the viewer's stream."""
        viewer = self.viewers.get((sid, caller))
        if viewer is None:
            raise ValueError("session not open")
        before = max(0, min(before, len(viewer.history)))
        start = max(0, before - PAGE)
        updates = [u for message in viewer.history[start:before] for u in message]
        viewer.send({"ev": "older", "updates": updates, "start": start})
        return {"start": start}

    async def _detach(self, sid: str, caller: str) -> None:
        viewer = self.viewers.pop((sid, caller), None)
        if viewer is not None:
            viewer.close()
            with contextlib.suppress(Exception):
                await self.core.call("detach", id=sid, sub=caller)

    def forget(self, caller: str) -> None:
        """The participant left: its streams stop; the sessions live on."""
        self.clients.discard(caller)
        for sid, who in [k for k in self.viewers if k[1] == caller]:
            asyncio.create_task(self._detach(sid, who))

    # -- core events --------------------------------------------------------------------------

    def _on_event(self, msg: dict) -> None:
        ev = msg.get("ev")
        if "sub" in msg:  # a session event for one viewer
            viewer = self.viewers.get((str(msg.get("id")), str(msg.get("sub"))))
            if viewer is None or ev == "request" and question(msg.get("request") or {}):
                return
            viewer.event({k: v for k, v in msg.items() if k not in ("id", "sub")})
            if ev == "closed":
                self.viewers.pop((viewer.sid, viewer.caller), None)
                viewer.close()
        elif ev == "request" and not question(msg.get("request") or {}):
            self._tell("acpRequest", {"request": trimmed(msg.get("request") or {})})
        elif ev == "resolved":
            self._tell(
                "acpResolved", {"request": msg.get("request"), "session": msg.get("session")}
            )
        elif ev in ("sessions", "closed"):
            # A change during the send goes out after it: the last state always reaches clients.
            self._dirty = True
            if self._changed is None or self._changed.done():
                self._changed = asyncio.create_task(self._announce())

    async def _announce(self) -> None:
        while self._dirty:
            self._dirty = False
            await asyncio.sleep(0.3)  # one call for a burst of changes
            await self._send_all("acpSessionsChanged", {})

    def _tell(self, method: str, payload: dict) -> None:
        asyncio.create_task(self._send_all(method, payload))

    async def _send_all(self, method: str, payload: dict) -> None:
        for who in list(self.clients):
            try:
                await self.room.local_participant.perform_rpc(
                    destination_identity=who,
                    method=method,
                    payload=json.dumps(payload, ensure_ascii=False),
                )
            except Exception as e:  # the client may be gone already
                logger.debug("{} to {} failed: {}", method, who, e)

    def aclose(self) -> None:
        for viewer in self.viewers.values():
            viewer.close()
        self.viewers.clear()
        with contextlib.suppress(ValueError):
            self.core.listeners.remove(self._on_event)
