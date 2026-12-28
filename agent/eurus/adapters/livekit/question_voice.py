"""Eurus' side of a code agent's question: it asks it once by voice, answers it with what was
already decided or passes it to the user, and takes it out of the queue without closing it
(the pause lives in the ACP host). Contract: docs/acp.md."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass

from livekit.agents import function_tool
from loguru import logger

from eurus.application import questions as Q

QUESTION_INSTRUCTIONS = (
    "The code agent of {where} stopped and waits for an answer (question_id {question_id}, "
    "kind {kind}).\n"
    "Question: {title}\n{detail}\nOptions (id: label, consequence):\n{options}\n"
    "If an approved spec, the task summary or what the user already said in their own words "
    "settles it, answer with `question_answer` giving the option and the `source`, and tell "
    "the user in one sentence what you answered and from where.{only_user} Otherwise ask the "
    "user in plain words what has to be decided, the options and which one is recommended, "
    "without ids or code. When they answer, call `question_answer` with the option they chose "
    "and their own words, never your interpretation, and confirm in one sentence that it "
    "arrived. If more than one question is open and their answer does not say which, ask."
)
ONLY_USER = " This one is an approval: only the user can answer it."

QUESTION_TOOL = {
    "name": "question_answer",
    "description": (
        "The questions that keep code agent sessions paused. Without option or text it lists "
        "the open ones (what is missing, why, options, recommended). With them it sends the "
        "answer to the paused agent: what the user decided, or, for a plain doubt, what the "
        "approved spec, task summary or the user's earlier words already settle (give "
        "`source`). Errors: user_only (ask the user), already_answered (say so, send nothing), "
        "which (several are open: ask which), source_required, auto_reply_limit (ask the user)."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "question_id": {"type": "string"},
            "option": {"type": "string", "description": "Id of one of the offered options."},
            "text": {"type": "string", "description": "The user's own words, or your answer."},
            "source": {
                "type": "string",
                "description": "Where the answer was already decided, when you answer alone.",
            },
        },
        "additionalProperties": False,
    },
}


@dataclass(kw_only=True)
class PendingQuestion(Q.Asked):
    request: dict


class QuestionVoice:
    """Owned by `AcpVoice`, which gives it the queue, the core, the labels and the user turns."""

    def __init__(self, voice, speech_timeout: float) -> None:
        self.voice, self.speech_timeout = voice, speech_timeout
        self.open = Q.Desk()
        self.tool = function_tool(self._answer_tool, raw_schema=QUESTION_TOOL)

    async def add(self, request: dict) -> None:
        rid = str(request.get("id") or "")
        if not rid or rid in self.open:
            return
        pending = PendingQuestion(
            request_id=rid,
            session=str(request.get("session") or ""),
            asked_at_turn=self.voice._user_turns,
            request=request,
        )
        self.open[rid] = pending
        # `question_answer` shows up with the first question and stays.
        base = getattr(self.voice.runtime.agent, "base_tools", None)
        if isinstance(base, list) and self.tool not in base:
            base.append(self.tool)
            await self.voice.runtime.agent.rebuild()
        title = str((request.get("card") or {}).get("title") or "")
        await self.voice.queue.post(Q.entry(pending, "agent_question", title))

    def resolved(self, rid: str) -> None:
        if rid in self.open:
            self.open.cancel(rid)
            del self.open[rid]
            self.voice.queue.resolve("acp", rid)

    async def ask(self, pending: PendingQuestion) -> bool:
        pending.asked, pending.asked_at_turn = True, self.voice._user_turns
        heard = (pending.session, pending.request.get("turn"))
        if pending.session == self.voice.runtime.state.bridge and self.voice.live.told == heard:
            # The agent just asked it aloud. After this delivery: `said` wakes the queue.
            asyncio.get_running_loop().call_soon(self.said)
            return True
        card = pending.request.get("card") or {}
        options = "\n".join(
            f"- {o.get('id')}: {o.get('label')}"
            + (f", {o['effect']}" if o.get("effect") else "")
            + (" (recommended)" if o.get("recommended") else "")
            for o in card.get("options") or []
        )
        try:
            self.voice.runtime.session.generate_reply(
                instructions=QUESTION_INSTRUCTIONS.format(
                    where=self.voice.labels.get(pending.session) or "a session",
                    question_id=pending.request_id,
                    kind=card.get("kind"),
                    title=card.get("title"),
                    detail=card.get("detail") or "",
                    options=options or "(free answer)",
                    only_user=ONLY_USER if pending.request.get("userOnly") else "",
                )
            )
        except Exception as exc:
            logger.warning("Question prompt failed | {}", exc)
            return False
        return True

    def said(self) -> None:
        """Eurus finished speaking: an asked question leaves the queue (the other notices go on)
        and stays open for the card, the chat and `question_answer`."""
        for pending in self.open.waiting():
            if pending.asked and not pending.spoken:
                pending.spoken = True
                self.voice.queue.voice.wake()  # answerable without the wake word
                self.voice.queue.resolve("acp", pending.request_id)

    def watch(self, pending: PendingQuestion) -> None:
        """If it never finishes sounding, it still stops blocking the queue."""
        asyncio.get_running_loop().call_later(
            self.speech_timeout, self.voice.queue.resolve, "acp", pending.request_id
        )

    async def _answer_tool(self, raw_arguments: dict) -> str:
        rid = raw_arguments.get("question_id") or None
        option = str(raw_arguments.get("option") or "") or None
        text = str(raw_arguments.get("text") or "").strip()
        if not option and not text:
            listed = [
                {"question_id": p.request_id, "session": self.voice.labels.get(p.session)
                 or p.session, "userOnly": p.request.get("userOnly") is True,
                 **(p.request.get("card") or {})}
                for p in self.open.waiting()
            ]  # fmt: skip
            return json.dumps({"ok": True, "questions": listed}, ensure_ascii=False)
        if rid is None and len(self.open.waiting()) > 1:
            return json.dumps({"ok": False, "code": "which"})
        pending = self.open.open(rid)
        if pending is None:
            return json.dumps({"ok": False, "code": "already_answered"})
        # Who answered is the turns' word, never the model's.
        by = pending.by(self.voice._user_turns)
        source = str(raw_arguments.get("source") or "").strip()
        replies = self.voice.auto_replies
        if by == "eurus":
            if pending.request.get("userOnly"):
                return json.dumps({"ok": False, "code": "user_only"})
            if not source:
                return json.dumps({"ok": False, "code": "source_required"})
            if replies.get(pending.session, 0) >= self.voice.agents_cfg["auto_reply_limit"]:
                return json.dumps({"ok": False, "code": "auto_reply_limit"})
        args = {"request": pending.request_id, "by": by, "text": text, "source": source}
        if option:
            args["option"] = option
        try:
            result = await self.voice.core.call("respond", **args)
        except Exception as exc:
            return json.dumps({"ok": False, "code": "failed", "detail": str(exc)})
        if result.get("ok"):
            if by == "eurus":
                replies[pending.session] = replies.get(pending.session, 0) + 1
            self.resolved(pending.request_id)
            return json.dumps({"ok": True, "by": by})
        return json.dumps({"ok": False, "code": result.get("error") or "failed"})
