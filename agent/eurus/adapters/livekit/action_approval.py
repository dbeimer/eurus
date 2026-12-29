"""An MCP call that acts for the user waits here, with its exact arguments, until they say yes:
on the card of the client or by voice (docs/mcp.md, «Aprobación antes de actuar»). The model can
only ask for it: what runs is what was held, and a judge reads the user's own words."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from livekit import rtc
from livekit.agents import RunContext, function_tool
from loguru import logger

from eurus.adapters.livekit.proactive import queue_for
from eurus.agent.tool_search import ATTACHED, NOTICE
from eurus.application import approvals
from eurus.application.proactive import Entry
from eurus.tools.recall_tool import offload

CONTEXT = "approval"
SOURCE = "approval"
CARD_TIMEOUT = 3600.0
RESULT_CAP = 1000
OPTIONS = [
    {"optionId": "accept", "name": "Aprobar", "kind": "allow_once"},
    {"optionId": "reject", "name": "Rechazar", "kind": "reject_once"},
]
NEEDS_APPROVAL = (
    "needs_approval (approval_id {id}): nothing was done yet. The user has a card on screen with "
    "the exact content. Ask them now, in one plain sentence, whether to do it, saying what it is "
    "and who it reaches. With their answer call `action_approve`: approved=true only for a clear "
    "yes to this very action; approved=false if they refuse it or want it different, and then "
    "call the tool again with the change."
)
NOT_CLEAR = (
    "needs_user: what they said is not a clear yes to this exact action, so nothing was done. "
    "Ask them again, or reject it and call the tool with what they want changed."
)
NOT_READ = (
    "needs_user: their answer could not be checked, so nothing was done. Ask them to press "
    "«Aprobar» on the card."
)
UNKNOWN = "Nothing waits for approval with that id: it was already answered on screen or withdrawn."


@dataclass
class Held:
    server: str
    tool: str
    arguments: dict
    run: Callable[[RunContext | None], Awaitable[str]]
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    since: float = field(default_factory=time.time)

    @property
    def title(self) -> str:
        return f"Eurus quiere usar {self.tool} en {self.server}"


class ActionApprovals:
    def __init__(self, room, runtime, voice, judge) -> None:
        self.room, self.runtime, self.voice, self.judge = room, runtime, voice, judge
        self.open: dict[str, Held] = {}
        self.tool = function_tool(self._approve, name="action_approve")

    async def hold(self, server: str, tool: str, arguments: dict, run) -> str:
        """What the model reads instead of the result."""
        call = (server, tool, arguments)
        held = next(
            (h for h in self.open.values() if (h.server, h.tool, h.arguments) == call), None
        )
        if held is None:
            held = Held(*call, run)
            self.open[held.id] = held
            logger.info("Aprobación | pedida | {} {}", server, tool)
            self.runtime._spawn(self._card(held))
            self.runtime._spawn(self.judge.warm())
            self.runtime.agent.registry.activate({CONTEXT}, tool)
            await self.runtime.agent.rebuild()
        return NEEDS_APPROVAL.format(id=held.id)

    async def clear(self) -> None:
        for held in list(self.open.values()):
            self._take(held)
            await self._withdraw(held)

    def _take(self, held: Held) -> bool:
        """Whoever answers first gets it, once."""
        if self.open.pop(held.id, None) is None:
            return False
        if not self.open:
            self.runtime.agent.registry.release({CONTEXT}, "approval_resolved")
            self.runtime._spawn(self.judge.close())
        return True

    # -- on screen -------------------------------------------------------------------------------

    async def _rpc(self, method: str, payload: dict, timeout: float) -> dict:
        raw = await self.room.local_participant.perform_rpc(
            destination_identity=self.voice._client_identity(),
            method=method,
            payload=json.dumps(payload, ensure_ascii=False),
            response_timeout=timeout,
        )
        return json.loads(raw or "{}")

    async def _card(self, held: Held) -> None:
        detail = approvals.detail(held.arguments)
        payload = {
            "requestId": held.id,
            "question": held.title,
            "card": {"title": held.title, "detail": detail},
            "options": OPTIONS,
        }
        try:
            answer = await self._rpc("requestPermissionFromBrain", payload, CARD_TIMEOUT)
        except Exception as exc:
            timeout = rtc.RpcError.ErrorCode.RESPONSE_TIMEOUT
            if getattr(exc, "code", None) == timeout and self._take(held):
                await self._withdraw(held)  # a late press would do nothing
            logger.warning("Aprobación | sin tarjeta, queda la voz | {}", exc)
            return
        if not self._take(held):
            return
        accepted = answer.get("optionId") == "accept"
        logger.info("Aprobación | {} en pantalla | {}", "sí" if accepted else "no", held.tool)
        await self.voice.note_closed(
            held.title,
            [{"id": o["optionId"], "label": o["name"]} for o in OPTIONS],
            {"option": "accept" if accepted else "reject"},
        )
        if accepted:
            await self._tell(held)

    async def _tell(self, held: Held) -> None:
        """Nobody waits for the result of what was approved on screen: it goes as a notice."""
        try:
            kind, text = "action_done", await held.run(None)
        except Exception as exc:
            kind, text = "action_failed", str(exc)
        text = f"{held.tool} ({held.server}): {offload(text, limit=RESULT_CAP)}"
        await queue_for(self.runtime).post(Entry(SOURCE, kind, held.id, text, subject=held.id))

    async def _withdraw(self, held: Held) -> None:
        try:
            await self._rpc("withdrawPermissionFromBrain", {"requestId": held.id}, 3.0)
        except Exception as exc:
            logger.debug("Aprobación | tarjeta no retirada | {}", exc)

    # -- by voice, or typed ----------------------------------------------------------------------

    def _said(self, since: float) -> tuple[str, bool]:
        """The conversation since it was asked, and whether the user spoke in it."""
        lines, user = [], False
        for item in self.runtime.session.history.items:
            extra = getattr(item, "extra", None) or {}
            if item.type != "message" or item.created_at < since:
                continue
            if item.role not in ("user", "assistant") or ATTACHED in extra or NOTICE in extra:
                continue
            user = user or item.role == "user"
            who = "User" if item.role == "user" else "Assistant"
            lines.append(f"{who}: {item.text_content or ''}")
        return "\n".join(lines), user

    async def _approve(self, context: RunContext, approval_id: str, approved: bool) -> str:
        """The user's answer to an action that waits for their approval (`needs_approval`).

        With a yes it is done now, exactly as they were asked, and you get its result. Their own
        words are checked: `needs_user` means they did not clearly approve it.

        Args:
            approval_id: The id that `needs_approval` gave.
            approved: True only if the user clearly said yes to that very action.
        """
        held = self.open.get(approval_id)
        if held is None:
            return UNKNOWN
        if approved:
            said, spoke = self._said(held.since)
            if not spoke:
                return NOT_CLEAR
            action = f"{held.tool} ({held.server})\n{approvals.detail(held.arguments)}"
            verdict = await self.judge.ask(f"APPROVE\nAction: {action}\nSaid since:\n{said}")
            if not verdict:
                return NOT_READ
            if not verdict.startswith("YES"):
                return NOT_CLEAR
        if not self._take(held):
            return UNKNOWN
        logger.info("Aprobación | {} de palabra | {}", "sí" if approved else "no", held.tool)
        self.runtime._spawn(self._withdraw(held))
        return await held.run(context) if approved else "Rejected: it will not be done."


def register(room, runtime, voice, judge) -> ActionApprovals:
    approvals = ActionApprovals(room, runtime, voice, judge)
    runtime.mcp.approvals = approvals
    runtime.agent.base_tools += [approvals.tool]  # published by the `rebuild` that follows
    runtime.interaction.before_reset.append(approvals.clear)
    return approvals
