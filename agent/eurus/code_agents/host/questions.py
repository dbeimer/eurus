"""A session that asks is paused: its turn is over, the question is kept (and saved) until one
answer closes it, and meanwhile nothing else reaches the agent."""

from __future__ import annotations

from pathlib import Path

from eurus.application import cards
from eurus.application import questions as Q
from eurus.code_agents.host.core import CORE, HostError, Session, now_ms
from eurus.code_agents.ops import models_in


def ask(s: Session, card: dict, turn: str = "") -> dict:
    """Pauses `s` with `card`. A session holds one question: the first stays."""
    if s.question is None:
        starts = card.get("kind") == "code" or bool(card.get("handoff"))
        if s.kind == "task" and card.get("handoff") and not card.get("flow"):
            card = Q.with_models(card, offered(s), s.model())
        if folder := starts and card.get("cwd"):
            card = {**card, "detail": f"{card.get('detail') or ''}\n\nCarpeta: {folder}".strip()}
        if starts and not _in_git(folder or s.cwd):
            warning = "Sin git: se escribirá directamente en la carpeta original."
            card = {**card, "detail": f"{card.get('detail') or ''}\n\n{warning}".strip()}
        if card.get("kind") == "form":
            card = cards.of_task(card, s.task or "")
        s.question_count += 1
        s.question = {
            "id": f"q-{now_ms()}-{s.id}-{s.question_count}", "session": s.id, "kind": "question",
            "card": card, "userOnly": card.get("kind") in Q.USER_ONLY, "task": s.last_task,
            "turn": turn,
        }  # fmt: skip
        if cards.is_form(s.question):
            s.question |= cards.start(card)
        CORE.ask({"ev": "request", "request": s.question})
        CORE.changed()
    return s.question


def offered(s: Session) -> list[dict]:
    """The models its agent offers at this moment."""
    return models_in(s.options)[0]


def _in_git(cwd: str) -> bool:
    path = Path(cwd).expanduser()
    return any((p / ".git").exists() for p in (path, *path.parents))


def drop(s: Session) -> None:
    """The session goes away, or starts over: its question and held answers with it."""
    s.held = []
    if s.question is None:
        return
    rid, s.question = s.question["id"], None
    CORE.broadcast({"ev": "resolved", "request": rid, "session": s.id, "option": None})


class Own:
    """Eurus's own card with fields: no session asks, so nothing pauses and the answer goes back to
    Eurus. ponytail: one at a time and not saved across restarts; the sessions' file is theirs."""

    id = "eurus"
    question: dict | None = None


OWN = Own()


def ask_own(card: dict) -> dict:
    """Opens Eurus's card; the one it replaces closes without an answer."""
    if card.get("kind") != "form":
        raise HostError("a card with parts is required")
    if old := OWN.question:
        CORE.broadcast({"ev": "resolved", "request": old["id"], "session": OWN.id, "option": None})
    OWN.question = {
        "id": f"q-{now_ms()}-{OWN.id}", "session": OWN.id, "kind": "question", "card": card,
        "userOnly": True, "task": None, "turn": "",
    } | cards.start(card)  # fmt: skip
    CORE.ask({"ev": "request", "request": OWN.question})
    return OWN.question


def find(rid: str) -> Session | Own | None:
    everyone = [OWN, *CORE.sessions.values()]
    return next((s for s in everyone if (s.question or {}).get("id") == rid), None)


def open_questions() -> list[dict]:
    return [s.question for s in [OWN, *CORE.sessions.values()] if s.question]


async def dismiss(rid: str, message: str, prompt) -> dict:
    """Takes back a question, unanswered (it cannot be offered yet, or the user discarded it):
    the agent is told why."""
    s = find(rid)
    if s is None:
        return {"ok": False, "error": "already_answered"}
    if s is OWN:  # nobody to prompt: Eurus gets it with the event
        OWN.question = None
        CORE.broadcast({"ev": "resolved", "request": rid, "session": s.id, "option": None,
                        "message": message})  # fmt: skip
        return {"ok": True}
    sent = await _send(s, message, prompt)
    if sent.get("error"):
        return {"ok": False, "error": sent["error"]}
    CORE.broadcast({"ev": "resolved", "request": rid, "session": s.id, "option": None})
    CORE.changed()
    return {"ok": True}


def answer_turn(question: dict, ack: bool = False, seen: bool = False) -> str:
    """The turn that carries the answer. A flow's stays `flow-` so its engine judges it; an
    `ack` one is not announced, nor a `seen` one (answered on screen)."""
    stamp = f"{now_ms()}-{question['id'][-6:]}"
    if question["turn"].startswith("flow-"):
        return f"flow-answer-{stamp}"
    prefix = Q.ACK_TURN if ack else Q.SEEN_TURN if seen else "turn-"
    return f"{prefix}{stamp}"


async def _send(s: Session, message: str, prompt, ack: bool = False, seen: bool = False) -> dict:
    """Closes the question with `message`: now, or held until the session can take it. On any
    other error the question is open again."""
    question, s.question = s.question, None
    turn = answer_turn(question, ack, seen)
    if not (s.busy or s.starting or s.external):
        try:
            sent = await prompt(s.id, message, turn, None, None)
        except HostError as exc:
            sent = {"error": str(exc)}
        except BaseException:
            s.question = question
            raise
        if sent.get("error") != "busy":
            if sent.get("error"):
                s.question = question
            return sent
    s.held.append({"message": message, "turn": turn})
    return {"queued": True}


async def deliver(s: Session, prompt) -> None:
    """The held answers, once the session is free. With a new question they wait for its answer;
    if it cannot take them they stay for its next turn."""
    if not s.held or s.question or s.busy or s.starting or s.external:
        return
    turns = [h["turn"] for h in s.held]
    work = [t for t in turns if not t.startswith(Q.ACK_TURN)] or turns
    turn = next((t for t in turns if t.startswith("flow-")), work[-1])
    await prompt(s.id, [], turn, None, None)  # `prompt` puts them in


def _change(s: Session, m: dict) -> dict:
    """Applies the operations of `m` to the form `s` waits on and tells every client."""
    by = "eurus" if m.get("by") == "eurus" else "user"
    via, rev = str(m.get("via") or ""), m.get("rev")
    seen = rev if isinstance(rev, int) and not isinstance(rev, bool) else None
    before = s.question["rev"] if cards.is_form(s.question) else None
    s.question, out = cards.apply(s.question, m.get("ops"), seen, by, via)
    if out["ok"] and s.question["rev"] != before:
        state = {k: s.question[k] for k in ("rev", "values", "selected")}
        state["history"] = s.question["history"][-3:]
        CORE.ask({"ev": "card", "request": s.question["id"], "session": s.id, "by": by,
                  "via": via, "changed": out["changed"], **state})  # fmt: skip
        CORE.persist()
    return out


def change(rid: str, m: dict) -> dict:
    """Operations on an open form: it stays open and the agent is not told."""
    s = find(rid)
    return _change(s, m) if s else {"ok": False, "error": "already_answered"}


async def respond(rid: str, m: dict, prompt) -> dict:
    """The first valid answer closes the question and reaches the agent once. `prompt` sends
    it; a session that is busy gets it when it is free (`queued`), and if it cannot be sent the
    question stays open."""
    s = find(rid)
    if s is None:
        return {"ok": False, "error": "already_answered"}
    question = s.question
    by = "eurus" if m.get("by") == "eurus" else "user"
    option = m.get("option") if isinstance(m.get("option"), str) else None
    text = str(m.get("text") or "").strip()
    if not option and not text:
        return {"ok": False, "error": "empty_answer"}
    if refused := Q.refusal(question["card"], by):
        return {"ok": False, "error": refused}
    form = cards.is_form(question)
    if form and option == "cancel" and by == "user":
        title = question["card"]["title"]
        why = f"Respuesta a tu pregunta «{title}»: el usuario canceló la tarjeta sin responderla."
        return await dismiss(rid, why, prompt)
    if form:
        if option not in (None, "send"):
            return {"ok": False, "error": "unsupported"}
        if m.get("ops"):  # what was still being written when it was sent
            out = _change(s, m)
            if not out["ok"]:
                return out
            question = s.question
        if option and (empty := cards.missing(question)):
            return {"ok": False, "error": "missing", "missing": empty}
    if s is OWN:  # Eurus asked: it gets what was answered with the event
        message = Q.reply_message(question["card"], option, text, by, "", question)
        OWN.question = None
        CORE.broadcast(
            {"ev": "resolved", "request": rid, "session": OWN.id, "option": option, "by": by,
             "text": text, "values": question["values"], "message": message}
        )  # fmt: skip
        return {"ok": True, "session": OWN.id}
    model, models = m.get("model"), question["card"].get("models") or []
    if model and models:
        model = Q.match_model(models, str(model))
        if model is None:
            return {"ok": False, "error": "model_unavailable", "models": models}
    message = Q.reply_message(
        question["card"], option, text, by, str(m.get("source") or "").strip(),
        question if form else None,
    )  # fmt: skip
    if CORE.voices and Q.starts_code(question, s.kind, option):
        # Eurus is there to start it (`to_code`): this goes with the handoff.
        s.question = None
        s.held.append({"message": message, "turn": answer_turn(question, ack=True)})
        sent = {"queued": True}
    else:
        seen = by == "user" and m.get("via") == "screen"
        sent = await _send(s, message, prompt, Q.carried_out(question, s.kind, option), seen)
    if sent.get("error"):
        return {"ok": False, "error": sent["error"]}
    CORE.broadcast(
        {"ev": "resolved", "request": rid, "session": s.id, "option": option, "by": by,
         "text": text, "model": model or None}
    )  # fmt: skip
    CORE.changed()
    if sent.get("queued"):
        return {"ok": True, "session": s.id, "queued": True}
    return {"ok": True, "session": s.id, "turnId": sent.get("turnId")}
