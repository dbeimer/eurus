"""A session that asks is paused: its turn is over, the question is kept (and saved) until one
answer closes it, and meanwhile nothing else reaches the agent."""

from __future__ import annotations

from pathlib import Path

from eurus.application import questions as Q
from eurus.code_agents.host.core import CORE, HostError, Session, now_ms


def ask(s: Session, card: dict, turn: str = "") -> dict:
    """Pauses `s` with `card`. A session holds one question: the first stays."""
    if s.question is None:
        if card.get("kind") == "code" and not _in_git(s.cwd):
            warning = "Sin git: se escribirá directamente en la carpeta original."
            card = {**card, "detail": f"{card.get('detail') or ''}\n\n{warning}".strip()}
        s.question_count += 1
        s.question = {
            "id": f"q-{now_ms()}-{s.id}-{s.question_count}", "session": s.id, "kind": "question",
            "card": card, "userOnly": card.get("kind") in Q.USER_ONLY, "task": s.last_task,
            "turn": turn,
        }  # fmt: skip
        CORE.ask({"ev": "request", "request": s.question})
        CORE.changed()
    return s.question


def _in_git(cwd: str) -> bool:
    return any((p / ".git").exists() for p in (Path(cwd), *Path(cwd).parents))


def drop(s: Session) -> None:
    """The session goes away, or starts over: its question with it."""
    if s.question is None:
        return
    rid, s.question = s.question["id"], None
    CORE.broadcast({"ev": "resolved", "request": rid, "session": s.id, "option": None})


def find(rid: str) -> Session | None:
    return next((s for s in CORE.sessions.values() if (s.question or {}).get("id") == rid), None)


def open_questions() -> list[dict]:
    return [s.question for s in CORE.sessions.values() if s.question]


async def dismiss(rid: str, message: str, prompt) -> dict:
    """Takes back a question that cannot be offered yet: the agent is told why, nobody answers."""
    s = find(rid)
    if s is None:
        return {"ok": False, "error": "already_answered"}
    question, s.question = s.question, None
    sent = await prompt(s.id, message, answer_turn(question), None, None)
    if sent.get("error"):
        s.question = question
        return {"ok": False, "error": sent["error"]}
    CORE.broadcast({"ev": "resolved", "request": rid, "session": s.id, "option": None})
    CORE.changed()
    return {"ok": True}


def answer_turn(question: dict) -> str:
    """The turn that carries the answer. A flow's stays `flow-` so its engine judges it."""
    stamp = f"{now_ms()}-{question['id'][-6:]}"
    return f"flow-answer-{stamp}" if question["turn"].startswith("flow-") else f"turn-{stamp}"


async def respond(rid: str, m: dict, prompt) -> dict:
    """The first valid answer closes the question and reaches the agent once. `prompt` sends
    it; if it cannot, the question stays open."""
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
    message = Q.reply_message(
        question["card"], option, text, by, str(m.get("source") or "").strip()
    )
    s.question = None
    try:
        sent = await prompt(s.id, message, answer_turn(question), None, None)
    except HostError as exc:
        sent = {"error": str(exc)}
    except BaseException:
        s.question = question
        raise
    if sent.get("error"):
        s.question = question
        return {"ok": False, "error": sent["error"]}
    CORE.broadcast(
        {"ev": "resolved", "request": rid, "session": s.id, "option": option, "by": by,
         "text": text}
    )  # fmt: skip
    CORE.changed()
    return {"ok": True, "session": s.id, "turnId": sent.get("turnId")}
