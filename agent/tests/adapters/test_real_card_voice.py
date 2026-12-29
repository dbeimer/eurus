"""Opt-in check of the fast way with a real model (it spends tokens): what each phrase does to the
card, not how it is written.

EURUS_REAL_CARDS=anthropic/claude-haiku-5-5 \\
    uv run python -m pytest tests/adapters/test_real_card_voice.py -s
"""

import asyncio
import json
import os
import time

import pytest

from eurus.adapters import card_voice
from eurus.application import cards
from eurus.application import questions as Q

WANTED = os.environ.get("EURUS_REAL_CARDS", "")
ATTEMPTS = 3

PARTS = [
    {"id": "que", "type": "multi", "label": "¿Qué incluimos?",
     "options": ["Escritorio", "iPhone", "Documentación"], "value": ["Documentación"]},
    {"id": "canal", "type": "one", "label": "Canal", "options": ["Estable", "Beta"],
     "value": "Estable"},
    {"id": "usuarios", "type": "slider", "label": "Usuarios al inicio", "min": 0, "max": 100,
     "step": 10, "value": 20},
    {"id": "correo", "type": "yesno", "label": "¿Avisamos por correo?"},
    {"id": "nota", "type": "text", "label": "Nota de la versión", "optional": True},
]  # fmt: skip
DOC = "Documentación"
# The user's last change before each phrase: the users, from 10 to 20.
SIMPLE = [
    ("en canal, la beta", {"canal": "Beta"}),
    ("la segunda del primero también", {"que": ["iPhone", DOC]}),
    ("mejor sin documentación", {"que": []}),
    ("súbelo a cincuenta", {"usuarios": 50}),
    ("que no avise a nadie", {"correo": False}),
    ("no, como estaba", {"usuarios": 10}),
    ("sí, avísales por correo", {"correo": True}),
    ("mete también el escritorio", {"que": ["Escritorio", DOC]}),
    ("quiero que salga en las tres cosas", {"que": ["Escritorio", "iPhone", DOC]}),
    ("empezamos con ochenta usuarios", {"usuarios": 80}),
    ("en la nota pon: arreglos de voz", {"nota": "arreglos de voz"}),
    ("la dos, la segunda opción", {"canal": "Beta"}),
    ("deshaz eso", {"usuarios": 10}),
    ("beta y con cuarenta usuarios", {"canal": "Beta", "usuarios": 40}),
    ("ponlo al máximo", {"usuarios": 100}),
    ("solo el iPhone", {"que": ["iPhone"]}),
    ("make it the beta channel", {"canal": "Beta"}),
    ("add the iPhone too", {"que": ["iPhone", DOC]}),
    ("don't send any email", {"correo": False}),
    ("take that back", {"usuarios": 10}),
]
OTHER = [
    "¿cuál me recomiendas?", "escríbeme tú la nota", "ponlo todo como creas", "ya está, publícalo",
    "pon la otra", "¿qué hora es?", "envíala", "¿qué diferencia hay entre estable y beta?",
    "abre el navegador", "no sé, ¿tú qué harías?", "pon el canal alfa", "espera un momento",
    "luego lo vemos", "what does this card do?", "send it", "pregúntale al agente por qué lo pide",
    "sube el volumen", "cancela la tarjeta", "pon doscientos usuarios", "me gusta cómo queda",
]  # fmt: skip


def question() -> dict:
    card = Q.card({"kind": "form", "title": "Preparar la publicación", "parts": PARTS})
    q = {"id": "q", "card": card, **cards.start(card)}
    q["values"]["usuarios"] = 10
    return cards.apply(q, [{"op": "set", "at": "usuarios", "value": 20}], 0, "user", "voice")[0]


def same(got: dict, wanted: dict) -> bool:
    def plain(values):
        return {k: v.casefold().strip(" .") if k == "nota" else v for k, v in values.items()
                if v not in ([], "")}  # fmt: skip

    return plain(got) == plain(wanted)


@pytest.mark.skipif(not WANTED, reason="set EURUS_REAL_CARDS=provider/model")
@pytest.mark.asyncio
async def test_simple_orders_are_done_and_the_rest_left_to_the_brain():
    provider, _, model = WANTED.partition("/")
    interpret = card_voice.create(provider, model or None)
    assert interpret is not None, "no credentials for that provider"
    gate, times = asyncio.Semaphore(4), []

    async def one(text: str, wanted: dict | None) -> str:
        q = question()
        async with gate:
            start = time.monotonic()
            ops = await interpret(text, q)
            times.append(time.monotonic() - start)
        after = cards.apply(q, ops, q["rev"], "user", "voice")[0] if ops else q
        if same(after["values"], {**q["values"], **(wanted or {})}):
            return "ok"
        print(f"  {text!r}: {json.dumps(ops, ensure_ascii=False)}")
        return "nothing" if after["values"] == q["values"] else "wrong"

    async def several(phrases) -> list[str]:
        return await asyncio.gather(*(one(*p) for p in phrases for _ in range(ATTEMPTS)))

    simple = await several(SIMPLE)
    other = await several([(text, None) for text in OTHER])
    times.sort()
    median, nine = times[len(times) // 2], times[int(len(times) * 0.9)]
    print(f"\n{WANTED}: simple {simple.count('ok')}/{len(simple)}, wrong {simple.count('wrong')}")
    print(f"other {other.count('ok')}/{len(other)}; median {median:.2f} s, 9 of 10 {nine:.2f} s")
    assert simple.count("wrong") == 0 and simple.count("ok") >= 0.95 * len(simple)
    assert other.count("ok") == len(other)
