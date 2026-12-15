"""Session-owned bounded event subscriptions and captured tool execution context."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime


@dataclass(frozen=True)
class RuntimeEvent:
    type: str
    payload: dict
    session_id: str = ""
    conversation_id: int = 0
    timestamp: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def to_dict(self) -> dict:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict())


Listener = Callable[[RuntimeEvent], Awaitable[None]]


class Subscription:
    def __init__(self, owner: EventBus, listener: Listener | None) -> None:
        self.owner = owner
        self.queue: asyncio.Queue[RuntimeEvent] = asyncio.Queue(owner.capacity)
        self.dropped = 0
        self.closed = False
        self._closed_event = asyncio.Event()
        self.task = asyncio.create_task(self._consume(listener)) if listener else None

    def push(self, event: RuntimeEvent) -> None:
        if self.closed:
            return
        if self.queue.full():
            self.queue.get_nowait()
            self.dropped += 1
        self.queue.put_nowait(event)

    async def get(self) -> RuntimeEvent:
        if self.closed:
            raise StopAsyncIteration
        if self.dropped:
            count, self.dropped = self.dropped, 0
            return RuntimeEvent("EVENTS_DROPPED", {"count": count}, self.owner.session_id)
        pending = asyncio.create_task(self.queue.get())
        closed = asyncio.create_task(self._closed_event.wait())
        try:
            done, _ = await asyncio.wait((pending, closed), return_when=asyncio.FIRST_COMPLETED)
            if closed in done:
                raise StopAsyncIteration
            return pending.result()
        finally:
            pending.cancel()
            closed.cancel()
            await asyncio.gather(pending, closed, return_exceptions=True)

    async def _consume(self, listener: Listener) -> None:
        while True:
            event = await self.get()
            try:
                await listener(event)
            except Exception:
                # Telemetry listeners must not terminate the conversation or each other.
                continue

    async def aclose(self) -> None:
        if self.closed:
            return
        self.closed = True
        self._closed_event.set()
        self.owner._subscriptions.discard(self)
        if self.task:
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task
        while not self.queue.empty():
            self.queue.get_nowait()


class EventBus:
    def __init__(self, session_id: str, *, capacity: int = 256) -> None:
        if capacity < 1:
            raise ValueError("event capacity must be positive")
        self.session_id, self.capacity = session_id, capacity
        self._subscriptions: set[Subscription] = set()
        self.closed = False

    def subscribe(self, listener: Listener | None = None) -> Subscription:
        if self.closed:
            raise RuntimeError("event bus closed")
        subscription = Subscription(self, listener)
        self._subscriptions.add(subscription)
        return subscription

    async def emit(
        self, event_type: str, payload: dict, *, conversation_id: int = 0
    ) -> RuntimeEvent:
        event = RuntimeEvent(event_type, payload, self.session_id, conversation_id)
        if not self.closed:
            for subscription in tuple(self._subscriptions):
                subscription.push(event)
        return event

    async def stream(self) -> AsyncIterator[RuntimeEvent]:
        subscription = self.subscribe()
        try:
            while not subscription.closed:
                try:
                    event = await subscription.get()
                except StopAsyncIteration:
                    return
                yield event
        finally:
            await subscription.aclose()

    async def aclose(self) -> None:
        self.closed = True
        for subscription in tuple(self._subscriptions):
            await subscription.aclose()


@dataclass(frozen=True)
class EventContext:
    bus: EventBus
    conversation_id: int

    @contextlib.contextmanager
    def bind(self):
        token = _tool_events.set(self)
        try:
            yield self
        finally:
            _tool_events.reset(token)


_tool_events: ContextVar[EventContext | None] = ContextVar("eurus_tool_events", default=None)


async def emit(event_type: str, payload: dict) -> None:
    """Emit only into an explicitly bound tool context; standalone tools have no listeners."""
    context = _tool_events.get()
    if context is not None:
        await context.bus.emit(event_type, payload, conversation_id=context.conversation_id)
