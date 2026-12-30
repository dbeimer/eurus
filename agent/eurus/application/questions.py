"""Questions that stop a code agent: the card it ends its turn with, who may answer it, and the
ask-wait-choose bookkeeping Eurus' voice shares between permissions and questions.

Stdlib only; no transport.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field

from eurus.application import cards
from eurus.application.mailbox import Entry

log = logging.getLogger(__name__)

KINDS = ("plan", "choice", "input", "review", "analysis", "code", "form")
ANALYSIS = ("review", "analysis")  # the cards that approve a task's analysis
APPROVALS = ("approve", "go", "accept")
# Approvals: only the user answers them, whatever the agent or Eurus say.
USER_ONLY = frozenset({"plan", "review", "analysis", "code", "form"})
# What the card that approves a plan and starts its code offers, whatever the agent wrote.
START_OPTIONS = [
    {"id": "approve", "label": "Aprobar y empezar", "recommended": True,
     "effect": "Se guardan el plan y los criterios, y empieza el código"},
    {"id": "later", "label": "Aprobar y dejar para después",
     "effect": "Queda aprobado; el código se empieza cuando quieras"},
    {"id": "change", "label": "Cambiar algo"},
]  # fmt: skip
_BLOCK = re.compile(r"^```eurus-card[ \t]*\n(.*?)^```[ \t]*$", re.S | re.M)
DETAIL_CAP = 4000
# The turn that only carries an answer Eurus itself carries out: what the agent says back
# («entendido») is no news. Its id tells it, so it survives restarts and a late delivery.
ACK_TURN = "turn-ack-"
# The turn of an answer given on screen: the user sees what it brings there, never announced.
SEEN_TURN = "turn-seen-"


def _text(value, cap: int = 300) -> str:
    return value.strip()[:cap] if isinstance(value, str) else ""


def _option(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    label = _text(raw.get("label")) or _text(raw.get("id"))
    if not label:
        return None
    out = {"id": _text(raw.get("id")) or label, "label": label}
    if effect := _text(raw.get("effect")):
        out["effect"] = effect
    if raw.get("recommended") is True:
        out["recommended"] = True
    return out


def _criterion(raw) -> dict | None:
    """`{text, command?, by_user?}`: what a line of checklist.md can hold. A command of several
    lines, or with its separator, cannot be kept as it was accepted: it stays as plain text."""
    if not isinstance(raw, dict) or not (text := _text(raw.get("text"))):
        return None
    out = {"text": " ".join(text.replace("·", "-").split())}
    command = _text(raw.get("command"), 4000)
    if raw.get("by_user") is True:
        out["by_user"] = True
    elif command and len(command) < 4000 and "\n" not in command and " · " not in command:
        out["command"] = command
    return out


def criteria_lines(card: dict) -> str:
    """The criteria of a plan card in words, for who hears it instead of seeing it."""
    listed = "\n".join(
        f"- {c['text']}" + (" (the user checks it)" if c.get("by_user") else "")
        for c in card.get("criteria") or []
    )
    return f"\nAcceptance criteria:\n{listed}" if listed else ""


def card(raw) -> dict:
    """A card from what an agent wrote (dict or JSON text). Anything that cannot be read is an
    `input` with its text: it still pauses the session."""
    data = raw
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
    fields = None
    if isinstance(data, dict) and data.get("kind") == "form":
        fields = cards.form(data)
        if fields is None:  # nothing to fill in: its text, as any card that cannot be read
            data = {**data, "kind": None}
    if not isinstance(data, dict) or data.get("kind") not in KINDS or not _text(data.get("title")):
        text = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
        title = _text(data.get("title")) if isinstance(data, dict) else ""
        return {"kind": "input", "title": title or "El agente pregunta",
                "detail": text.strip()[:DETAIL_CAP], "options": []}  # fmt: skip
    if fields:
        detail = _text(data.get("detail"), DETAIL_CAP)
        return {
            "kind": "form", "title": _text(data["title"]), "detail": detail, "options": [], **fields
        }  # fmt: skip
    listed = data.get("options") if isinstance(data.get("options"), list) else []
    options = [o for o in map(_option, listed) if o]
    out = {"kind": data["kind"], "title": _text(data["title"]),
           "detail": _text(data.get("detail"), DETAIL_CAP), "options": options}  # fmt: skip
    for key in ("path", "recommendation", "level", "flow", "cwd", "model", "model_reason"):
        if value := _text(data.get(key), 1000):
            out[key] = value
    listed = data.get("criteria") if isinstance(data.get("criteria"), list) else []
    criteria = [c for c in map(_criterion, listed) if c]
    if data["kind"] in ("plan", *ANALYSIS) and criteria:
        out["criteria"] = criteria
    if isinstance(data.get("handoff"), dict):  # a proposed coding session (docs/tasks.md)
        out["handoff"] = data["handoff"]
        if folder := out.get("cwd") or _text(data["handoff"].get("cwd"), 1000):
            out["cwd"] = folder  # on the card: the user approves where it will write
        if out["kind"] in ANALYSIS:
            out["options"] = [dict(o) for o in START_OPTIONS]
    return out


def match_model(models: list[dict], wanted: str | None) -> str | None:
    """The id of `wanted` (an id or a name) among the models an agent offers; None if it is not
    one of them."""
    key = (wanted or "").strip().casefold()
    for field_ in ("id", "name"):
        for m in models:
            if key and str(m.get(field_) or "").casefold() == key:
                return m["id"]
    return None


def with_models(card: dict, models: list[dict], current: str | None) -> dict:
    """A card that starts code in its own session: the models its agent offers now, with the
    proposed one, or the one in use, marked."""
    proposed = match_model(models, card.get("model"))
    out = {k: v for k, v in card.items() if k not in ("model", "model_reason")}
    if models:
        out |= {"models": models, "model": proposed or current}
        if proposed and card.get("model_reason"):
            out["model_reason"] = card["model_reason"]
    return out


def told(block: str) -> str | None:
    """An `info` card in words, for who does not draw it; None for any other block. It is only
    shown: it asks nothing and leaves nobody waiting."""
    try:
        data = json.loads(block)
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("kind") != "info":
        return None
    lines = [_text(data.get("title")), _text(data.get("detail"), DETAIL_CAP)]
    listed = data.get("parts") if isinstance(data.get("parts"), list) else []
    for part in (p for p in listed if isinstance(p, dict)):
        said = [_text(part.get("label")), _text(part.get("text"), DETAIL_CAP)]
        if part.get("type") == "progress":
            said.append(f"{part.get('value', 0)}/{part.get('max', 100)}")
        lines.append(": ".join(s for s in said if s))
        for c in part.get("cards") if isinstance(part.get("cards"), list) else []:
            if isinstance(c, dict):
                lines.append(f"- {c.get('front', '')} → {c.get('back', '')}")
        rows = cards.written_rows(part)
        for row in rows if isinstance(rows, list) else []:
            cells = row.values() if isinstance(row, dict) else row
            cells = cells if isinstance(row, dict | list) else [cells]  # a bare text or number
            lines.append("- " + " – ".join(str(c) for c in cells))
    return "\n".join(line for line in lines if line)[:DETAIL_CAP]


def own_form(said: str) -> dict | None:
    """The last card with fields written in a reply of Eurus, as written (with what is right)."""
    for block in reversed(_BLOCK.findall(said)):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("kind") == "form":
            return data
    return None


def parse(text: str) -> tuple[dict | None, str]:
    """`(card to answer, text of an agent's final message)`: a card to answer leaves the text,
    an `info` one stays in it as words."""
    asked = [block for block in _BLOCK.findall(text) if told(block) is None]
    said = _BLOCK.sub(lambda m: told(m[1]) or "", text).strip()
    return (card(asked[-1]) if asked else None), said


def refusal(card: dict, by: str) -> str | None:
    """Why `by` cannot answer this card; None when it can."""
    return "user_only" if by != "user" and card.get("kind") in USER_ONLY else None


def starts_code(question: dict, session_kind: str | None, option: str | None) -> bool:
    """This answer turns the session that asked into the one that writes the code: it gets it
    with the handoff, in the turn that works."""
    card = question.get("card") or {}
    asks = card.get("kind") in ("code", *ANALYSIS) and card.get("handoff")
    return bool(session_kind == "task" and asks and not card.get("flow") and option in APPROVALS)


def carried_out(question: dict, session_kind: str | None, option: str | None) -> bool:
    """Eurus does what this answer decides, not the agent: launching a flow for the code a task
    session proposed, postponing it, or running the commands Eurus asked to accept. Any other
    session writes its code itself, and its result is news."""
    if session_kind != "task":
        return False
    card = question.get("card") or {}
    if card.get("handoff") and card.get("kind") in ("code", *ANALYSIS):
        return option == "later" or option in APPROVALS
    # Eurus' own cards name no turn; its only plan is the one of the commands.
    return card.get("kind") == "plan" and not question.get("turn") and option == "accept"


def reply_message(
    card: dict, option: str | None, text: str, by: str, source: str = "", form: dict | None = None
) -> str:
    """What the agent gets: the option chosen and the words used, and who answered. `form`: the
    question itself, when it has fields."""
    lines = [f"Respuesta a tu pregunta «{card.get('title')}»:"]
    if form is not None:
        state = "Tarjeta enviada" if option else "El usuario no envió la tarjeta. Tenía"
        lines.append(f"{state}: {json.dumps(cards.answers(form), ensure_ascii=False)}")
    elif option:
        chosen = next((o for o in card.get("options") or [] if o.get("id") == option), None)
        lines.append(f"Opción elegida: {chosen['label'] if chosen else option} (`{option}`).")
    if text:
        lines.append(f"Con estas palabras: {text}")
    who = "el usuario" if by == "user" else "Eurus, con lo que ya estaba decidido"
    lines.append(f"Respondió {who}." + (f" Fuente: {source}." if source else ""))
    lines.append("Empieza diciendo en una frase qué entendiste y sigue.")
    return "\n".join(lines)


# ── Ask, wait, choose ───────────────────────────────────────────────────────


@dataclass(kw_only=True)
class Asked:
    """Something put to the user that waits for a choice."""

    request_id: str
    session: str = ""  # empty from old clients
    asked_at_turn: int = 0  # user turns when it was asked; a later turn means the user spoke
    asked: bool = False  # the drain already put it to the model
    spoken: bool = False  # it has sounded once
    handle: object = None  # the speech that asks it
    answering: bool = False  # Eurus is sending the answer: what it says then is not the question
    future: asyncio.Future = field(default_factory=lambda: asyncio.get_event_loop().create_future())

    def by(self, user_turns: int) -> str:
        return "user" if user_turns > self.asked_at_turn else "eurus"

    def hush(self) -> None:
        """It was answered elsewhere: Eurus stops asking it. Only its own speech is cut."""
        if self.handle is None or self.answering or self.handle.done():
            return
        try:
            self.handle.interrupt()
        except Exception as exc:
            log.warning("Answered question not cut | %s", exc)


class Desk(dict):
    """The open ones by request id, in arrival order."""

    def waiting(self) -> list:
        return [p for p in self.values() if not p.future.done()]

    def oldest(self):
        return next(iter(self.waiting()), None)

    def open(self, request_id: str | None):
        """The named one still open, or the oldest when not named."""
        if request_id is None:
            return self.oldest()
        pending = self.get(request_id)
        return pending if pending is not None and not pending.future.done() else None

    def cancel(self, request_id: str) -> bool:
        """True if it was open: whoever waits on it gets None."""
        pending = self.open(request_id) if request_id else None
        if pending is None:
            return False
        pending.future.set_result(None)
        return True

    async def wait(self, pending: Asked, timeout: float):
        """The choice; TimeoutError leaves it open for another round."""
        return await asyncio.wait_for(asyncio.shield(pending.future), timeout)


def entry(pending: Asked, kind: str, text: str) -> Entry:
    """Its place in the voice queue: asked at the next safe moment, before the notices."""
    return Entry(
        "acp",
        kind,
        pending.request_id,
        text,
        "question",
        pending,
        subject=pending.session,
        origin=(pending.session, pending.request_id),
    )
