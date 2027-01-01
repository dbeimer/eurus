"""An action in the user's name waits, with its exact arguments, as one more permission of
`AcpVoice`: on a card and by voice (docs/mcp.md, «Aprobación antes de actuar»)."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Awaitable, Callable
from functools import partial

from loguru import logger

from eurus.adapters.livekit.acp_rpc import CARD_TIMEOUT, PendingPermission
from eurus.adapters.livekit.question_voice import OWN
from eurus.agent.tool_search import ATTACHED, NOTICE
from eurus.application.approvals import detail
from eurus.application.proactive import Entry
from eurus.tools.recall_tool import offload

SOURCE = "approval"
RESULT_CAP = 1000
OPTIONS = [
    {"id": "accept", "label": "Aprobar", "intent": "allow"},
    {"id": "reject", "label": "Rechazar", "intent": "deny"},
]
NEEDS_APPROVAL = (
    "needs_approval (request_id {id}): nothing was done yet. The user has a card on screen with "
    "the exact content. Ask them now, in one plain sentence, whether to do it, saying what it is "
    "and who it reaches. With their answer call `permission_choose`: `accept` only for a clear "
    "yes to this very action; `reject` if they refuse it or want it different, and then call the "
    "tool again with the change."
)
NOT_CLEAR = (
    "needs_user: what they said is not a clear yes to this exact action, so nothing was done. "
    "Ask them again, or reject it and call the tool with what they want changed."
)
NOT_READ = (
    "needs_user: their answer could not be checked, so nothing was done. Ask them to press "
    "«Aprobar» on the card."
)
REJECTED = "Rejected: it will not be done."
ANSWERED = "Already answered on screen or withdrawn."


class ActionApprovals:
    def __init__(self, voice, judge) -> None:
        self.voice, self.judge = voice, judge
        # (request id, status, text) of what happens to a held call; `tool_events` sets it.
        self.on_status: Callable[[str, str, str], None] | None = None
        self._unanswered: set[str] = set()
        self._refused: dict[str, list[Callable[[str, str], None]]] = {}
        voice.labels[OWN] = "Eurus"

    async def hold(self, question: str, arguments: dict, run: Callable[[], Awaitable[str]]) -> str:
        """What the model reads instead of the result of `run`."""
        return NEEDS_APPROVAL.format(id=await self.request(question, arguments, run))

    async def request(
        self,
        question: str,
        arguments: dict,
        run: Callable[[], Awaitable[str]],
        refused: Callable[[str, str], None] | None = None,
    ) -> str:
        """The id of the card that waits for the user; the same call shares one. `refused` gets
        that id and `rejected` or `cancelled` (expired, withdrawn) if it closes without a yes."""
        held = next(
            (
                p
                for p in self.voice.pending.waiting()
                if (p.question, p.tool_call.get("rawInput")) == (question, arguments)
            ),
            None,
        )
        if held is None:
            held = await self._open(question, arguments, run)
        if refused is not None:
            self._refused.setdefault(held.request_id, []).append(refused)
        return held.request_id

    def _report(self, held: PendingPermission, status: str, text: str = "") -> None:
        self._unanswered.discard(held.request_id)
        refused = self._refused.pop(held.request_id, ())
        if status in ("rejected", "cancelled"):
            for tell in refused:
                tell(held.request_id, status)
        if self.on_status is not None:
            self.on_status(held.request_id, status, text)

    async def _run(self, held: PendingPermission, run) -> str:
        self._report(held, "in_progress")
        try:
            text = await run()
        except BaseException as exc:  # an interrupted call too: its card never stays running
            self._report(held, "failed", str(exc))
            raise
        self._report(held, "completed", text)
        return text

    async def _open(self, question: str, arguments: dict, run) -> PendingPermission:
        held = PendingPermission(
            request_id=uuid.uuid4().hex[:8],
            session=OWN,
            question=question,
            options=OPTIONS,
            tool_call={"title": question, "rawInput": arguments},
            asked=True,
            asked_at_turn=self.voice._user_turns,
            user_only=True,
        )
        held.on_choice = partial(self._chosen_by_voice, held, run, time.time())
        held.future.add_done_callback(lambda _: self._closed(held))
        self.voice.pending[held.request_id] = held
        self._unanswered.add(held.request_id)
        asyncio.get_running_loop().call_later(
            CARD_TIMEOUT, self.voice.pending.cancel, held.request_id
        )
        self.voice._track(asyncio.create_task(self._on_screen(held, run)))
        self.voice._track(asyncio.create_task(self.judge.warm()))
        await self.voice._enter("action_approval", "permission")
        logger.info("Aprobación | pedida | {}", question)
        return held

    def _closed(self, held: PendingPermission) -> None:
        if held.request_id in self._unanswered:  # expired or withdrawn
            self._report(held, "cancelled")
        self.voice._signal("withdrawPermissionFromBrain", held.request_id)
        self.voice._forget(held.request_id)
        self.voice._track(asyncio.create_task(self.judge.close()))

    async def _on_screen(self, held: PendingPermission, run) -> None:
        action = f"{held.question}\n{detail(held.tool_call['rawInput'])}"
        try:
            option = await self.voice.ask_card(held.request_id, action, OPTIONS)
        except Exception as exc:
            logger.warning("Aprobación | sin tarjeta, queda la voz | {}", exc)
            return
        if held.future.done():
            return
        logger.info("Aprobación | {} en pantalla | {}", option, held.question)
        if option == "accept":
            self._unanswered.discard(held.request_id)  # `_run` reports it
        else:
            self._report(held, "rejected" if option == "reject" else "cancelled")
        await self.voice.cancel_permission({"requestId": held.request_id, "option": option})
        if option == "accept":
            await self._run_and_tell(held, run)

    async def _run_and_tell(self, held: PendingPermission, run) -> None:
        try:
            kind, text = "action_done", await self._run(held, run)
        except Exception as exc:
            kind, text = "action_failed", str(exc)
        text = f"{held.question}: {offload(text, limit=RESULT_CAP)}"
        await self.voice.queue.post(
            Entry(SOURCE, kind, held.request_id, text, subject=held.request_id)
        )

    async def _chosen_by_voice(
        self, held: PendingPermission, run, since: float, option: dict
    ) -> str:
        accepted = option["intent"] == "allow"
        if accepted:
            action = f"{held.question}\n{detail(held.tool_call['rawInput'])}"
            verdict = await self.judge.ask(f"REPLY\n{action}\nUser says:\n{self._said(since)}")
            if not verdict:
                return NOT_READ
            if not verdict.startswith("YES"):
                return NOT_CLEAR
        if held.future.done():
            return ANSWERED
        if accepted:
            self._unanswered.discard(held.request_id)  # `_run` reports it
        else:
            self._report(held, "rejected")
        held.future.set_result(option["id"])
        logger.info("Aprobación | {} de palabra | {}", option["id"], held.question)
        return await self._run(held, run) if accepted else REJECTED

    def _said(self, since: float) -> str:
        return "\n".join(
            f"{item.role.capitalize()}: {item.text_content or ''}"
            for item in self.voice.runtime.session.history.items
            if item.type == "message"
            and item.role in ("user", "assistant")
            and item.created_at >= since
            and not {ATTACHED, NOTICE} & set(item.extra or {})
        )
