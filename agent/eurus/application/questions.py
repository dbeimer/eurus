"""Questions that stop a code agent: the card it ends its turn with, who may answer it, and the
ask-wait-choose bookkeeping Eurus' voice shares between permissions and questions.

Stdlib only; no transport.
"""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field

from eurus.application.mailbox import Entry

KINDS = ("plan", "choice", "input", "review", "analysis", "code")
# Approvals: only the user answers them, whatever the agent or Eurus say.
USER_ONLY = frozenset({"plan", "review", "analysis", "code"})
_BLOCK = re.compile(r"^```eurus-card[ \t]*\n(.*?)^```[ \t]*$", re.S | re.M)
DETAIL_CAP = 4000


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


def card(raw) -> dict:
    """A card from what an agent wrote (dict or JSON text). Anything that cannot be read is an
    `input` with its text: it still pauses the session."""
    data = raw
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
    if not isinstance(data, dict) or data.get("kind") not in KINDS or not _text(data.get("title")):
        text = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
        title = _text(data.get("title")) if isinstance(data, dict) else ""
        return {"kind": "input", "title": title or "El agente pregunta",
                "detail": text.strip()[:DETAIL_CAP], "options": []}  # fmt: skip
    listed = data.get("options") if isinstance(data.get("options"), list) else []
    options = [o for o in map(_option, listed) if o]
    out = {"kind": data["kind"], "title": _text(data["title"]),
           "detail": _text(data.get("detail"), DETAIL_CAP), "options": options}  # fmt: skip
    for key in ("path", "recommendation", "level", "flow"):
        if value := _text(data.get(key), 1000):
            out[key] = value
    if isinstance(data.get("handoff"), dict):  # a proposed coding session (docs/tasks.md)
        out["handoff"] = data["handoff"]
    return out


def parse(text: str) -> tuple[dict | None, str]:
    """`(card, text without its block)` of an agent's final message."""
    found = _BLOCK.findall(text)
    if not found:
        return None, text
    return card(found[-1]), _BLOCK.sub("", text).strip()


def refusal(card: dict, by: str) -> str | None:
    """Why `by` cannot answer this card; None when it can."""
    return "user_only" if by != "user" and card.get("kind") in USER_ONLY else None


def reply_message(card: dict, option: str | None, text: str, by: str, source: str = "") -> str:
    """What the agent gets: the option chosen and the words used, and who answered."""
    lines = [f"Respuesta a tu pregunta «{card.get('title')}»:"]
    if option:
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
    future: asyncio.Future = field(default_factory=lambda: asyncio.get_event_loop().create_future())

    def by(self, user_turns: int) -> str:
        return "user" if user_turns > self.asked_at_turn else "eurus"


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
