"""Clients watching Eurus's terminals over LiveKit (contract: docs/terminal.md).

The shells live in the terminal host (eurus/terminals); this call's agent answers the viewer
RPCs of the clients in its room and pours each terminal's bytes into a byte stream
`terminal/<id>` addressed to the viewer that opened it: first the scrollback, then live.
"""

from __future__ import annotations

import asyncio
import contextlib
import json

from loguru import logger

VIEWER_METHODS = (
    "terminalList",
    "terminalOpen",
    "terminalInput",
    "terminalResize",
    "terminalDetach",
    "terminalClose",
)


class _Viewer:
    """One `(terminal, participant)` stream; writes go out in order through a queue."""

    def __init__(self, participant, tid: str, caller: str) -> None:
        self.tid, self.caller = tid, caller
        self.queue: asyncio.Queue[bytes | None] = asyncio.Queue()
        self.task = asyncio.create_task(self._pump(participant))

    async def _pump(self, participant) -> None:
        writer = await participant.stream_bytes(
            self.tid, topic=f"terminal/{self.tid}", destination_identities=[self.caller]
        )
        try:
            while (chunk := await self.queue.get()) is not None:
                await writer.write(chunk)
        finally:
            with contextlib.suppress(Exception):
                await writer.aclose()

    def close(self) -> None:
        self.queue.put_nowait(None)


class TerminalRelay:
    def __init__(self, room, host) -> None:
        self.room, self.host = room, host
        self.viewers: dict[tuple[str, str], _Viewer] = {}
        host.on_closed.append(self._closed)

    def register(self) -> None:
        participant = self.room.local_participant
        for method in VIEWER_METHODS:
            participant.register_rpc_method(method, self._handler(method))
        self.room.on("participant_disconnected", lambda p: self.forget(p.identity))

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
        tid = _terminal_id(args)
        if method == "terminalList":
            return {"terminals": (await self.host.call("list"))["terminals"]}
        if method == "terminalOpen":
            await self._detach(tid, caller)  # reopening restarts the stream (scrollback again)
            viewer = _Viewer(self.room.local_participant, tid, caller)
            self.viewers[(tid, caller)] = viewer
            self.host.on_data[(tid, caller)] = viewer.queue.put_nowait
            extra = {k: args[k] for k in ("cwd", "title") if args.get(k)}
            try:
                await self.host.call("attach", id=tid, sub=caller, **extra)
            except Exception:
                await self._detach(tid, caller)
                raise
            return {"id": tid}
        if method == "terminalInput":
            await self.host.call("input", id=tid, data=str(args.get("data") or ""))
            return {"ok": True}
        if method == "terminalResize":
            await self.host.call("resize", id=tid, cols=args.get("cols"), rows=args.get("rows"))
            return {"ok": True}
        if method == "terminalDetach":  # the client closed its window: the shell ends too
            await self._detach(tid, caller, close=True)
            return {"ok": True}
        if method == "terminalClose":
            await self.host.call("close", id=tid)
            return {"ok": True}
        raise ValueError(f"Unknown method {method}")

    async def _detach(self, tid: str, caller: str, close: bool = False) -> None:
        viewer = self.viewers.pop((tid, caller), None)
        self.host.on_data.pop((tid, caller), None)
        if viewer is not None:
            viewer.close()
            with contextlib.suppress(Exception):
                await self.host.call("detach", id=tid, sub=caller, close=close)

    def forget(self, caller: str) -> None:
        """The participant left: its streams stop; the shells live on."""
        for tid, who in [k for k in self.viewers if k[1] == caller]:
            asyncio.create_task(self._detach(tid, who))

    def _closed(self, tid: str) -> None:
        for key in [k for k in self.viewers if k[0] == tid]:
            viewer = self.viewers.pop(key)
            self.host.on_data.pop(key, None)
            viewer.close()
            asyncio.create_task(self._notify_closed(viewer.caller, tid))

    async def _notify_closed(self, caller: str, tid: str) -> None:
        try:
            await self.room.local_participant.perform_rpc(
                destination_identity=caller,
                method="terminalClosed",
                payload=json.dumps({"id": tid}),
            )
        except Exception as e:  # the viewer may be gone already
            logger.debug("terminalClosed to {} failed: {}", caller, e)

    def aclose(self) -> None:
        for viewer in self.viewers.values():
            viewer.close()
        self.viewers.clear()
        with contextlib.suppress(ValueError):
            self.host.on_closed.remove(self._closed)


def _terminal_id(args: dict) -> str:
    if args.get("id"):
        return str(args["id"])
    if args.get("name"):
        return f"eurus:{args['name']}"
    if args.get("session"):
        return f"session:{args['session']}"
    return "eurus"
