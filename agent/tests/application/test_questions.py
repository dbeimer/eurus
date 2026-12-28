import asyncio
import json

import pytest

from eurus.application import questions as Q


def block(data) -> str:
    body = data if isinstance(data, str) else json.dumps(data)
    return f"Miré las dos.\n\n```eurus-card\n{body}\n```\n"


@pytest.mark.parametrize("kind", Q.KINDS)
def test_every_kind_is_read_and_approvals_are_the_users(kind):
    options = [{"id": "a", "label": "A", "effect": "x", "recommended": True}, {"label": "B"}, 3]
    card, rest = Q.parse(block({"kind": kind, "title": "¿Cómo?", "options": options}))
    assert rest == "Miré las dos."
    assert card["kind"] == kind and card["options"][0]["recommended"]
    assert card["options"][1] == {"id": "B", "label": "B"}
    assert Q.refusal(card, "user") is None
    assert Q.refusal(card, "eurus") == ("user_only" if kind in Q.USER_ONLY else None)


@pytest.mark.parametrize("body", ['{"kind": "choice", ', {"kind": "vote", "title": "t"}, "[1]"])
def test_unreadable_cards_still_pause_as_free_input(body):
    card, _ = Q.parse(block(body))
    assert card["kind"] == "input" and card["detail"] and card["options"] == []


def test_no_block_no_question():
    assert Q.parse("¿Seguimos?") == (None, "¿Seguimos?")
    assert Q.parse("escribe ```eurus-card``` al final")[0] is None


def test_the_reply_carries_choice_words_and_author():
    card = {"title": "¿Cómo?", "options": [{"id": "a", "label": "Por correo"}]}
    text = Q.reply_message(card, "a", "esa", "eurus", "la spec")
    assert "Por correo (`a`)" in text and "esa" in text and "Fuente: la spec" in text


@pytest.mark.asyncio
async def test_desk_waits_cancels_and_tells_who_answered():
    desk = Q.Desk()
    one, two = Q.Asked(request_id="1", asked_at_turn=2), Q.Asked(request_id="2")
    desk.update({"1": one, "2": two})
    assert desk.oldest() is one and desk.open("2") is two
    assert (one.by(2), one.by(3)) == ("eurus", "user")
    with pytest.raises(TimeoutError):
        await desk.wait(one, 0.01)
    assert desk.cancel("1") and not desk.cancel("1") and not desk.cancel("")
    assert await desk.wait(one, 1) is None and desk.oldest() is two
    await asyncio.sleep(0)
