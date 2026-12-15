"""Offline demo script and replies, independent of the live provider controller."""

import asyncio
import contextlib

from eurus.application.conversation import InteractionController
from eurus.application.events import RuntimeEvent
from eurus.application.state import ConversationState


class DemoInteractionController(InteractionController):
    def __init__(self, state: ConversationState) -> None:
        super().__init__(state)
        self.demo_task: asyncio.Task[None] | None = None

    def _start_reply(self, text: str) -> asyncio.Task[None]:
        return asyncio.create_task(self._demo_reply(text))

    async def _demo_reply(self, text: str) -> None:
        self.state.message("user", text)
        self.state.state = "thinking"
        await asyncio.sleep(0.1)
        self.state.message("assistant", f"Demo · Mensaje recibido: {text}")

    async def _settle(self) -> None:
        if self.demo_task is not None:
            self.demo_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.demo_task
        await super()._settle()

    async def aclose(self) -> None:
        if self.demo_task is not None:
            self.demo_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.demo_task
        await super().aclose()


async def demo_session(state: ConversationState, stopped: asyncio.Event) -> None:
    """Scripted presentation only: no credentials, devices or model calls."""
    state.state = "listening"
    await asyncio.sleep(0.6)
    state.message("user", "Hola Eurus, ¿qué puedes hacer?")
    state.state = "thinking"
    await state.on_event(
        RuntimeEvent(
            "TOOL_CALLED", {"tool": "skills_list"}, state.session_id, state.conversation_id
        )
    )
    await asyncio.sleep(0.7)
    await state.on_event(
        RuntimeEvent(
            "TOOL_RESULT",
            {"tool": "skills_list", "result": "6 skills disponibles"},
            state.session_id,
            state.conversation_id,
        )
    )
    state.state = "speaking"
    state.message(
        "assistant",
        "Puedo conversar contigo, buscar información y usar mis herramientas. "
        "Mi memoria y mis skills siguen siendo las mismas.",
    )
    await asyncio.sleep(1.5)
    state.state = "listening"
    await stopped.wait()
