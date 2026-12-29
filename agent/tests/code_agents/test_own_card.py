"""Eurus's own card: held by the host like a session's, with no session behind it."""

import pytest

from eurus.adapters.livekit.speech_stream import without_cards
from eurus.application import questions
from eurus.code_agents.host import questions as Q
from eurus.code_agents.host.core import CORE

CARD = {"kind": "form", "title": "T", "parts": [{"id": "p1", "type": "text", "label": "A"}]}


@pytest.mark.asyncio
async def test_it_is_filled_and_sent_without_a_session(monkeypatch):
    seen: list[dict] = []
    monkeypatch.setattr(CORE, "broadcast", seen.append)
    monkeypatch.setattr(CORE, "ask", seen.append)
    monkeypatch.setattr(CORE, "persist", lambda: None)
    monkeypatch.setattr(Q.OWN, "question", None)
    rid = Q.ask_own(questions.card(CARD))["id"]
    assert [q["id"] for q in Q.open_questions()] == [rid]
    assert Q.change(rid, {"ops": [{"op": "set", "at": "p1", "value": "x"}]})["ok"]
    out = await Q.respond(rid, {"option": "send"}, prompt=None)  # there is nobody to prompt
    assert out["ok"] and Q.OWN.question is None
    assert seen[-1]["ev"] == "resolved" and seen[-1]["values"] == {"p1": "x"}


@pytest.mark.asyncio
async def test_the_user_discards_it(monkeypatch):
    seen: list[dict] = []
    monkeypatch.setattr(CORE, "broadcast", seen.append)
    monkeypatch.setattr(CORE, "ask", seen.append)
    monkeypatch.setattr(Q.OWN, "question", None)
    rid = Q.ask_own(questions.card(CARD))["id"]
    out = await Q.respond(rid, {"option": "cancel"}, prompt=None)  # nothing has to be filled
    assert out["ok"] and Q.OWN.question is None
    assert seen[-1]["ev"] == "resolved" and "canceló" in seen[-1]["message"]


def test_only_a_card_with_parts():
    with pytest.raises(Exception, match="parts"):
        Q.ask_own(questions.card({"kind": "choice", "title": "T"}))


async def _spoken(chunks):
    async def said():
        for chunk in chunks:
            yield chunk

    return "".join([kept async for kept in without_cards(said())])


@pytest.mark.asyncio
async def test_a_card_eurus_writes_is_not_spoken_and_is_found():
    said = 'Ahí va.\n```eurus-card\n{"kind": "form", "title": "T", "parts": []}\n```\n'
    assert (await _spoken([said[i : i + 3] for i in range(0, len(said), 3)])).strip() == "Ahí va."
    code = "Mira:\n```py\nx = 1\n```\n| a |"
    assert await _spoken(list(code)) == code  # anything else is said as before
    assert questions.own_form(said)["title"] == "T"
    assert questions.own_form("Ahí va.") is None
