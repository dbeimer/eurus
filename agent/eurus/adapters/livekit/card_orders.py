"""Simple spoken orders on the open card with fields, applied before the brain and in silence.
The model call lives in `adapters/card_voice.py`. Contract: docs/acp.md, «Tarjetas con campos»."""

from __future__ import annotations

import asyncio
import json

from loguru import logger

from eurus.adapters import card_voice
from eurus.adapters.livekit.session import drop_preemptive


class CardOrders:
    """`voice`: AcpVoice, which knows the open questions. `interpret`: see `card_voice.create`."""

    def __init__(self, runtime, voice, interpret) -> None:
        self.runtime, self.voice, self.interpret = runtime, voice, interpret
        # What is being asked now: (words, request, version, answer).
        self._asked: tuple[str, str, int, asyncio.Task] | None = None

    def start(self, text: str) -> None:
        """Asks what `text` changes as soon as it is transcribed, before the turn ends."""
        form, text = self.voice.questions.form(), text.strip()
        if form is None or not text:
            return
        asked = (text, form["id"], form["rev"])
        if self._asked is not None:
            if self._asked[:3] == asked:
                return
            self._asked[3].cancel()  # the phrase went on, or the card changed
        points = self.voice.questions.points(form)
        self._asked = (*asked, asyncio.create_task(self.interpret(text, form, points)))

    async def takes(self, text: str, message) -> bool:
        """True when the turn was a clear change, already applied. Anything else is the brain's."""
        form = self.voice.questions.form()
        if form is None:
            return False
        self.start(text)
        if self._asked is None:
            return False
        (_, rid, rev, task), self._asked = self._asked, None
        ops = await asyncio.shield(task)
        if not ops:
            return False
        try:
            result = await self.voice.questions.change(rid, ops, rev, "user")
        except Exception as exc:
            logger.warning("Card order not applied | {}", exc)
            return False
        if not result.get("ok"):
            logger.info("Card order for the brain | {}", result.get("error"))
            return False
        drop_preemptive(self.runtime.agent)
        self.voice._user_turn()
        await self._note(message, text, form, ops)
        return True

    async def _note(self, message, text: str, form: dict, ops: list) -> None:
        """A turn without a reply is not kept by the SDK: the brain has to know what was said and
        what it did."""
        done = json.dumps(ops, ensure_ascii=False)
        line = f"{text}\n\n[Already applied to the card «{form['card']['title']}»: {done}]"
        agent = self.runtime.agent
        try:
            ctx = agent.chat_ctx.copy()
            ctx.add_message(role="user", content=line)
            await agent.update_chat_ctx(ctx)
        except Exception as exc:
            logger.warning("Card order not noted | {}", exc)
        logger.info("user | {}", text)
        self.runtime.state.message("user", text)


def register(runtime, voice, pipeline: dict) -> None:
    """Off without a model that can answer directly: then the brain does it all."""
    chosen = str(voice.agents_cfg.get("card_model") or "")
    if chosen:
        provider, _, model = chosen.partition("/")
    else:
        provider, model = pipeline.get("llm_provider", "openai"), pipeline.get("llm_model")
    interpret = card_voice.create(provider, model or None)
    if interpret is None:
        logger.info("Card orders | sin modelo directo ({}): decide el cerebro", provider)
        return
    runtime.agent.card_orders = CardOrders(runtime, voice, interpret)
