"""The «Contexto en vivo» window of a client (docs/context-view.md).

Subscribes to the bus and pushes each context change to the client by RPC `contextEvent`.
Nothing is sent until the worker binds a client that declares `client_context_show`.
"""

from __future__ import annotations

import asyncio
import json
import uuid

from loguru import logger

from eurus.application import event_types as ET

RPC_TIMEOUT = 5
PART_CHARS = 12000  # a LiveKit RPC payload stops at 15 KiB; parts are ASCII-escaped JSON
EVENTS = {
    ET.PROMPT_BUILT,
    ET.CONTEXT_ATTACHED,
    ET.TOOL_CONTEXT,
    ET.MEMORY_UPDATED,
    ET.CONVERSATION_RESET,
}


class ContextView:
    def __init__(self, bus=None) -> None:
        self.bus = bus
        self.room = None
        self.identity: str | None = None
        self.prompt: dict | None = None  # last PROMPT_BUILT message, for `contextSnapshot`
        self.attached: list[dict] = []  # CONTEXT_ATTACHED messages of this conversation
        self._replays: set[asyncio.Task] = set()

    def bind(self, room, identity: str | None) -> None:
        """The client that has the window (None: it left)."""
        self.room, self.identity = room, identity

    def register(self, participant) -> None:
        participant.register_rpc_method("contextSnapshot", self._snapshot)

    async def on_event(self, event) -> None:
        if event.type not in EVENTS:
            return
        message = {"event": event.type, "at": event.timestamp, "payload": event.payload}
        if event.type == ET.PROMPT_BUILT:
            self.prompt = message
        elif event.type == ET.CONTEXT_ATTACHED:
            self.attached.append(message)
        elif event.type == ET.CONVERSATION_RESET:
            self.attached.clear()
        await self._send(message)

    async def reset(self) -> None:
        """`before_reset` hook; the bus event keeps the reset in order with the rest."""
        if self.bus is not None:
            await self.bus.emit(ET.CONVERSATION_RESET, {})

    async def _snapshot(self, data) -> str:
        """Replies at once and replays the state as `replay` events: a prompt can be larger
        than an RPC response."""
        task = asyncio.create_task(self._replay())
        self._replays.add(task)
        task.add_done_callback(self._replays.discard)
        return json.dumps({"ok": True})

    async def _replay(self) -> None:
        for message in (self.prompt, *self.attached):
            if message is not None:
                await self._send({**message, "replay": True})

    async def _send(self, message: dict) -> None:
        if self.room is None or not self.identity:
            return
        try:
            raw = json.dumps(message, ensure_ascii=False)
            if len(raw.encode()) <= PART_CHARS:
                await self._rpc(raw)
                return
            raw = json.dumps(message)  # ASCII only: a part is exactly PART_CHARS bytes
            parts = [raw[i : i + PART_CHARS] for i in range(0, len(raw), PART_CHARS)]
            ident = uuid.uuid4().hex
            for index, part in enumerate(parts):
                chunk = {"id": ident, "index": index, "count": len(parts), "part": part}
                await self._rpc(json.dumps(chunk))
        except Exception as exc:  # the view never breaks the conversation
            logger.warning("Context view | {} failed: {}", message["event"], exc)

    async def _rpc(self, payload: str) -> None:
        await self.room.local_participant.perform_rpc(
            destination_identity=self.identity,
            method="contextEvent",
            payload=payload,
            response_timeout=RPC_TIMEOUT,
        )
