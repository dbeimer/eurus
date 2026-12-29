"""The fast way for a simple spoken order on the open card: one short call, apart from the
conversation, that turns what was said into operations. Same shape as `wake_address.py`.

It understands by meaning: nothing here looks for words. Whatever is not one clear change
(a doubt, a question, sending the card, a failure, a timeout) returns None and the brain takes
the turn as usual. See docs/acp.md, «Tarjetas con campos».
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable

from eurus.adapters.observability.logging import logger
from eurus.application import cards

TIMEOUT_SECONDS = 2.0
MAX_TOKENS = 600  # several rows in one phrase
ALLOWED = frozenset(cards.OPS)  # there is none to send the card
SYSTEM = """\
You turn what a user says aloud, in any language, into changes on the card they have in front of \
them. Answer with JSON only: {"kind": "simple", "ops": [...]} or {"kind": "other"}.

"simple": they clearly order one or more specific changes and every value is said or follows from \
the card. Operations:
{"op": "set", "at": "<part id>", "value": <value>}
{"op": "set", "at": "<part id>.<option text>", "value": true|false}  check or uncheck one option \
of a "multi" part, leaving the others
{"op": "set", "at": "<part id>.<row id>", "value": "<text>"}  rewrite a row of a "list"
{"op": "set", "at": "<part id>.<row id>.<column id>", "value": "<text>"}  one cell of a "table"
{"op": "set", "at": "<part id>.<number>", "value": true|false}  tick a point of a "checklist"; \
only those with by_user true, and never together with other operations
{"op": "add", "at": "<part id>", "value": "<text>" or {"<column id>": "<text>"}}  a new row, at \
the end or with "before" or "after": "<row id>"
{"op": "move", "at": "<part id>.<row id or option text>", "before" or "after": "<another one>"}  \
a row of a "list" or "table", or an option of an "order"
{"op": "remove", "at": "<part id>.<row id>"}  one operation per row; "value": [] with "set" on \
the part empties it
{"op": "select", "at": "<part id>"} or "<part id>.<row id>"  they only point at it
{"op": "undo"}  take back their last change
Values: "one" and "compare", the text of an option; "yesno", true or false; "slider", a \
number allowed by min, max and step; "text", exactly the words they dictate; null leaves it \
unanswered. Parts, options, rows and points are numbered as the user sees them; rows are named by \
their id. Parts without a number are only shown. "selected" and "recent" (oldest first) tell \
what they mean when they do not name it.

"other": anything else. A question, a comment, an opinion, something to write or choose for them, \
an order about another matter, sending or finishing the card, several readings, or a value that \
does not exist. If in doubt, "other": somebody else will ask them.

Examples, with a card: 1 "talla" (one: S, M, L; value M), 2 "extras" (multi: Bolsa, Lazo; value \
[Bolsa]), 3 "unidades" (slider 0-10, step 1; value 2), 4 "invitados" (list; 1: r1 Ana, 2: r2 \
Luis, 3: r3 Eva):
"mejor la grande" -> {"kind": "simple", "ops": [{"op": "set", "at": "talla", "value": "L"}]}
"no bag, and make it four" -> {"kind": "simple", "ops": [{"op": "set", "at": "extras.Bolsa", \
"value": false}, {"op": "set", "at": "unidades", "value": 4}]}
"fuera Ana y Eva" -> {"kind": "simple", "ops": [{"op": "remove", "at": "invitados.r1"}, \
{"op": "remove", "at": "invitados.r3"}]}
"put Luis first" -> {"kind": "simple", "ops": [{"op": "move", "at": "invitados.r2", "before": \
"r1"}]}
"¿cuánto cuesta el lazo?" -> {"kind": "other"}
"listo, pídelo" -> {"kind": "other"}\
"""


def read(answer: str) -> list[dict] | None:
    """The operations of a model's answer; None when it is not a simple change."""
    start, end = answer.find("{"), answer.rfind("}")
    try:
        data = json.loads(answer[start : end + 1])
    except ValueError:
        return None
    ops = data.get("ops") if isinstance(data, dict) and data.get("kind") == "simple" else None
    if not isinstance(ops, list) or not ops:
        return None
    if not all(isinstance(op, dict) and op.get("op") in ALLOWED for op in ops):
        return None
    return ops


def create(provider: str, model: str | None) -> Callable[..., Awaitable[list[dict] | None]] | None:
    """`await interpret(text, question, points)`, or None when that provider cannot answer
    directly (no credentials, or `acp`): then every order goes through the brain."""
    from eurus.adapters.livekit.factory import build_llm, provider_available

    if provider == "acp" or not provider_available(provider):
        return None
    from livekit.agents import APIConnectOptions, llm

    options = APIConnectOptions(max_retry=0, timeout=TIMEOUT_SECONDS)
    brain = None  # built on the first call: build_llm is async

    async def ask(text: str, question: dict, points: dict | None) -> str:
        nonlocal brain
        brain = brain or await build_llm(provider, model, max_tokens=MAX_TOKENS)
        card = {**cards.described(question, points), "recent": cards.recent(question)}
        ctx = llm.ChatContext()
        ctx.add_message(role="system", content=SYSTEM)
        ctx.add_message(
            role="user", content=f"Card: {json.dumps(card, ensure_ascii=False)}\nThey say: {text}"
        )
        answer = ""
        async with brain.chat(chat_ctx=ctx, conn_options=options) as stream:
            async for chunk in stream:
                if chunk.delta and chunk.delta.content:
                    answer += chunk.delta.content
                if chunk.usage:
                    logger.debug(
                        "Card voice | tokens in={} out={}",
                        chunk.usage.prompt_tokens,
                        chunk.usage.completion_tokens,
                    )
        return answer

    async def interpret(text: str, question: dict, points: dict | None = None) -> list[dict] | None:
        try:
            return read(await asyncio.wait_for(ask(text, question, points), TIMEOUT_SECONDS))
        except Exception as exc:  # network, timeout, quota: the brain takes the turn
            logger.warning("Card voice | falla la consulta ({}); decide el cerebro", exc)
            return None

    return interpret
