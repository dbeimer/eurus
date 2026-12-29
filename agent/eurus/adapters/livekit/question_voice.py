"""Eurus' side of a code agent's question: it asks it once by voice, answers it with what was
already decided or passes it to the user, and takes it out of the queue without closing it
(the pause lives in the ACP host). Contract: docs/acp.md."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass

from livekit.agents import StopResponse, function_tool
from loguru import logger

from eurus.application import cards
from eurus.application import questions as Q

# How to settle or ask one is in the fixed prompt (CODE_AGENTS_GUIDANCE, «Questions»).
QUESTION_INSTRUCTIONS = (
    "The code agent of {where} stopped and waits for an answer (question_id {question_id}, "
    "kind {kind}).\n"
    "Question: {title}\n{detail}\nOptions (id: label, consequence):\n{options}\n{models}"
    "{only_user}Answer it or ask the user now, as «Questions of a code agent» says."
)
MODELS = (
    "Approving starts the code in that same session. Models its agent offers now: {listed}. "
    "Proposed for the code: {model}{reason}.\n"
)
FORM_INSTRUCTIONS = (
    "The code agent of {where} stopped and shows the user a card with fields to fill in "
    "(question_id {question_id}).\n"
    "Title: {title}\n{detail}\nFields: {fields}\n"
    "Tell the user now, as «Questions of a code agent» says of these cards."
)
ONLY_USER = "This one is an approval: only the user can answer it.\n"

QUESTION_TOOL = {
    "name": "question_answer",
    "description": (
        "The questions that keep code agent sessions paused. Without option or text it lists "
        "the open ones (what is missing, why, options, recommended). With them it sends the "
        "answer to the paused agent: what the user decided, or, for a plain doubt, what the "
        "approved spec, task summary or the user's earlier words already settle (give "
        "`source`). Approving a card with `handoff` starts its code: do not ask again nor call "
        "code_start; say in one sentence that it starts, or that it is left for later. "
        "A card of kind `form` has `parts` with their `values`: change them with `ops`, only the "
        "ones the user asked for, and it stays open. A change is seen on screen, so say nothing "
        "about it, before or after: speak only if something is unclear or fails. Send it with "
        "option `send` only when the user says so; `text` alone closes it without sending, only "
        "if they do not want to fill it in. "
        "Errors: model_unavailable (say so and offer `models`), user_only (ask the user), "
        "already_answered (say so, send nothing), "
        "which (several are open: ask which), source_required, auto_reply_limit (ask the user), "
        "missing (fields still empty), ambiguous, invalid, stale (it changed: list again)."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "question_id": {"type": "string"},
            "option": {"type": "string", "description": "Id of one of the offered options."},
            "text": {"type": "string", "description": "The user's own words, or your answer."},
            "model": {
                "type": "string",
                "description": "With a card that offers `models`: the one the user chose for "
                "the code. Omit it to go with the proposed one.",
            },
            "ops": {
                "type": "array",
                "description": "Changes to a `form`, all or none. set: `at` is the id of a part, "
                "`part.option` with true or false for one option of a `multi`, `part.row` for "
                "the text of a row of a `list`, `part.row.column` for a cell of a `table`, or "
                "`part.number` with true or false for a point of a `checklist` the user checks "
                "(alone, without other changes). add: a new row at the end of a list or table, "
                "or `before` or `after` another; `value` is its text, or its cells by column. "
                "move: a row, or an option of an `order`, `before` or `after` another. remove: a "
                "row; several rows, several operations, without asking: undo brings them all "
                "back. undo: takes back the user's last change. Parts of type note, image, "
                "audio and progress are only shown.",
                "items": {
                    "type": "object",
                    "properties": {
                        "op": {"type": "string", "enum": list(cards.OPS)},
                        "at": {"type": "string"},
                        "before": {"type": "string", "description": "Id of a row, or an option."},
                        "after": {"type": "string", "description": "Id of a row, or an option."},
                        "value": {
                            "description": "one, compare: the option's text; multi: a list; order: "
                            "every option in its order; slider: a number; yesno: true or false; "
                            "text: a string; list, table: all its rows; null: unanswered."
                        },
                    },
                    "required": ["op"],
                },
            },
            "rev": {"type": "integer", "description": "The `rev` of the form you read."},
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
    ticked: tuple | None = None  # last points of a task ticked by voice: (card version, them)


OWN = "eurus"  # the session of a card Eurus itself makes


class QuestionVoice:
    """Owned by `AcpVoice`, which gives it the queue, the core, the labels and the user turns."""

    def __init__(self, voice, speech_timeout: float) -> None:
        self.voice, self.speech_timeout = voice, speech_timeout
        self.tasks = None  # the TaskEngine: whose checklists the cards show
        self.open = Q.Desk()
        self.exercises: dict[str, tuple] = {}  # its own: (as written, the host's part ids)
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
        await self.voice._enter("acp_question")  # how to ask it is in that context's guidance
        if pending.session == OWN:  # Eurus made it: there is nothing to announce
            pending.asked = True
            return
        title = str((request.get("card") or {}).get("title") or "")
        await self.voice.queue.post(Q.entry(pending, "agent_question", title))

    async def resolved(self, rid: str, event: dict | None = None) -> None:
        pending = self.open.get(rid)
        if pending is None:
            return
        pending.hush()
        self.open.cancel(rid)
        del self.open[rid]
        self.voice.queue.resolve("acp", rid)
        if pending.session == OWN:
            await self._own_answered(pending, event or {})
        elif not pending.answering:  # not answered by Eurus: the brain does not know yet
            card = pending.request.get("card") or {}
            title, options = card.get("title") or "La pregunta", card.get("options")
            await self.voice.note_closed(title, options, event or {})

    async def _own_answered(self, pending: PendingQuestion, event: dict) -> None:
        """Eurus's card was answered: it stays in the chat as left, correcting itself, and what
        was sent with its button reaches Eurus as a turn."""
        written = self.exercises.pop(pending.request_id, None)
        values = event.get("values")
        if values is None:  # discarded or replaced: it is no longer pending
            card = pending.request.get("card") or {}
            await self.voice.note_closed(card.get("title") or "La tarjeta", None, event)
            return
        if written:
            card, host = written
            # The app knows each part as it was written: by its id, or its label.
            sent = {
                str(p.get("id") or p.get("label")): values[h]
                for p, h in zip(card.get("parts") or [], host, strict=False)
                if h in values
            }
            try:
                await self.voice._client_rpc("cardSent", {**card, "sent": sent})
            except Exception as exc:
                logger.warning("Corrected card not drawn | {}", exc)
        if not pending.answering:  # by voice, Eurus is in that turn already
            self.voice.runtime.session.generate_reply(
                user_input=f"{event.get('message')}\nLa corrección ya se ve en la tarjeta."
            )

    # -- cards with fields -------------------------------------------------------------------

    def form(self) -> dict | None:
        """The open card with fields, when what the user says can only be about it."""
        waiting = self.open.waiting()
        if len(waiting) != 1 or self.voice.pending.waiting():
            return None  # another question or a permission waits: the brain tells them apart
        if self.voice.runtime.state.bridge not in (None, waiting[0].session):
            return None  # the user is talking to another session
        request = waiting[0].request
        return request if cards.is_form(request) else None

    def holds_form(self, session: str | None) -> bool:
        return any(p.session == session and cards.is_form(p.request) for p in self.open.waiting())

    def changed(self, msg: dict) -> None:
        """Somebody changed a form: what it holds now, without a turn nor a word."""
        pending = self.open.get(str(msg.get("request") or ""))
        if pending is not None and msg.get("rev", 0) >= pending.request.get("rev", 0):
            keys = ("rev", "values", "selected", "history")
            pending.request.update({k: msg[k] for k in keys if k in msg})

    def points(self, request: dict) -> dict[str, list[dict]]:
        """What the checklists shown in a form have now, by part."""
        return {
            p["id"]: [{k: x[k] for k in ("text", "state", "by_user")} for x in self._list(p)[1]]
            for p in request["card"]["parts"] if p["type"] == "checklist"
        }  # fmt: skip

    def _list(self, part: dict) -> tuple[str, list[dict]]:
        """The task a checklist part names and its points; empty when it is not there."""
        try:
            project, task = self.tasks.resolve(part["task"])
        except Exception as exc:  # no engine, or no such task: the card shows it empty too
            logger.info("Checklist of a card not read | {}", exc)
            return "", []
        return f"{project}/{task.id}", self.tasks.points(project, task.id)

    async def _tick(self, pending: PendingQuestion, ticks: list, by: str) -> dict:
        """Points of a task ticked by voice, all or none: only the user's own, as on screen."""
        done = []
        for part, number, on in ticks:
            ref, points = self._list(part)
            at = f"{part['id']}.{number}"
            if not 0 < number <= len(points):
                return {"ok": False, "error": "not_found", "at": at}
            if by != "user" or not points[number - 1]["by_user"]:
                return {"ok": False, "error": "invalid", "at": at,
                        "need": "a point the user checks, in the user's own words"}  # fmt: skip
            if points[number - 1]["done"] != on:
                done.append((part, number, on, ref))
        for _, number, on, ref in done:
            action = {"action": "check_point", "ref": ref, "index": number - 1, "open": not on}
            out = await self.tasks.act(action, by_user=True)
            if not out.get("ok"):
                return {"ok": False, "error": out.get("code") or "failed"}
        rev = pending.request["rev"]
        pending.ticked = (rev, [(part, number, not on) for part, number, on, _ in done])
        return {"ok": True, "rev": rev}

    async def change(self, rid: str, ops: list, rev: int | None, by: str = "user") -> dict:
        """Does the operations on a form: the host its own, the tasks those of their points."""
        pending = self.open.get(rid)
        if pending is not None and cards.is_form(pending.request):
            ticks = cards.ticks(pending.request, ops)
            if ticks is None:
                return {"ok": False, "error": "unsupported"}
            last, pending.ticked = pending.ticked, None
            undo = [op.get("op") for op in ops if isinstance(op, dict)] == ["undo"]
            if undo and last and last[1] and last[0] == pending.request["rev"]:
                out = await self._tick(pending, last[1], by)  # the last thing done was a point
                pending.ticked = None
                return out
            if ticks:
                return await self._tick(pending, ticks, by)
        return await self.voice.core.call("card", request=rid, ops=ops, rev=rev, by=by, via="voice")

    def _parts(self, request: dict) -> dict:
        """The parts of a form as the model needs them: numbered, without the files."""
        if not cards.is_form(request):
            return {}
        return {"parts": cards.described(request, self.points(request))["parts"]}

    async def _change_tool(self, pending: PendingQuestion, args: dict) -> str:
        """`question_answer` with `ops` and without an answer: silent when it goes well."""
        llm = getattr(self.voice.runtime.session, "llm", None)
        rev = args.get("rev") if isinstance(args.get("rev"), int) else None
        by = pending.by(self.voice._user_turns)
        try:
            result = await self.change(pending.request_id, args["ops"], rev, by)
        except Exception as exc:
            return json.dumps({"ok": False, "code": "failed", "detail": str(exc)})
        if not result.get("ok"):
            code = result.pop("error", None) or "failed"
            return json.dumps({**result, "ok": False, "code": code}, ensure_ascii=False)
        if getattr(llm, "provider", None) != "acp":
            raise StopResponse()  # it is on screen: nothing to say
        # An agent as brain closes its own turn: it needs the result to do so.
        return json.dumps(
            {"ok": True, "rev": result.get("rev"), "note": "Seen on screen: end without a word."}
        )

    async def ask(self, pending: PendingQuestion) -> bool:
        pending.asked, pending.asked_at_turn = True, self.voice._user_turns
        heard = (pending.session, pending.request.get("turn"))
        if pending.session == self.voice.runtime.state.bridge and self.voice.live.told == heard:
            # The agent just asked it aloud. After this delivery: `said` wakes the queue.
            asyncio.get_running_loop().call_soon(self.said)
            return True
        card = pending.request.get("card") or {}
        where = self.voice.labels.get(pending.session) or "a session"
        if cards.is_form(pending.request):
            return self._prompt(pending, FORM_INSTRUCTIONS.format(
                where=where, question_id=pending.request_id, title=card.get("title"),
                detail=card.get("detail") or "",
                fields=", ".join(p["label"] for p in card["parts"] if p["label"]),
            ))  # fmt: skip
        options = "\n".join(
            f"- {o.get('id')}: {o.get('label')}"
            + (f", {o['effect']}" if o.get("effect") else "")
            + (" (recommended)" if o.get("recommended") else "")
            for o in card.get("options") or []
        )
        models = card.get("models") or []
        reason = card.get("model_reason")
        return self._prompt(
            pending,
            QUESTION_INSTRUCTIONS.format(
                where=where,
                question_id=pending.request_id,
                kind=card.get("kind"),
                title=card.get("title"),
                detail=(card.get("detail") or "") + Q.criteria_lines(card),
                options=options or "(free answer)",
                models=MODELS.format(
                    listed=", ".join(f"{m['name']} ({m['id']})" for m in models),
                    model=card.get("model") or "the one in use",
                    reason=f", because {reason}" if reason else "",
                )
                if models
                else "",
                only_user=ONLY_USER if pending.request.get("userOnly") else "",
            ),
        )

    def _prompt(self, pending: PendingQuestion, instructions: str) -> bool:
        try:
            pending.handle = self.voice.runtime.session.generate_reply(instructions=instructions)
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
        ops = raw_arguments.get("ops") or None
        if not option and not text and not ops:
            listed = [
                {"question_id": p.request_id, "session": self.voice.labels.get(p.session)
                 or p.session, "userOnly": p.request.get("userOnly") is True,
                 **(p.request.get("card") or {}), **self._parts(p.request),
                 **{k: p.request[k] for k in ("rev", "values", "selected") if k in p.request}}
                for p in self.open.waiting()
            ]  # fmt: skip
            return json.dumps({"ok": True, "questions": listed}, ensure_ascii=False)
        if rid is None and len(self.open.waiting()) > 1:
            return json.dumps({"ok": False, "code": "which"})
        pending = self.open.open(rid)
        if pending is None:
            return json.dumps({"ok": False, "code": "already_answered"})
        if ops and not option and not text:
            return await self._change_tool(pending, raw_arguments)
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
        if model := str(raw_arguments.get("model") or "").strip():
            args["model"] = model
        if ops:
            args |= {"ops": ops, "rev": raw_arguments.get("rev")}
        pending.answering = True  # the host's `resolved` may arrive before this returns
        try:
            result = await self.voice.core.call("respond", **args)
        except Exception as exc:
            pending.answering = False
            return json.dumps({"ok": False, "code": "failed", "detail": str(exc)})
        if result.get("ok"):
            if by == "eurus":
                replies[pending.session] = replies.get(pending.session, 0) + 1
            await self.resolved(pending.request_id)
            return json.dumps({"ok": True, "by": by})
        pending.answering = False
        failed = {"ok": False, "code": result.get("error") or "failed"}
        failed |= {k: v for k, v in result.items() if k not in ("ok", "error")}
        return json.dumps(failed, ensure_ascii=False)
