"""Is an asleep turn that names Eurus spoken to it, or about it? One short call to the same
model and provider as the voice brain (`pipeline.llm_provider` / `pipeline.llm_model`).

Only turns that contain the name reach it, so it costs ~1 s on the phrase that wakes Eurus and
nothing while awake. Any failure or timeout returns None: WakeState falls back to the
name-position rule. See docs/wake-word.md.
"""

import asyncio
import time
from collections.abc import Awaitable, Callable

from eurus.adapters.observability.logging import logger

TIMEOUT_SECONDS = 2.0
SYSTEM = (
    "Decide si la frase, transcrita de voz en español, se dirige al asistente de voz llamado "
    "{name}: le habla, le pide o le pregunta algo ahora. Si solo lo menciona o cuenta algo "
    "sobre él a otra persona, no se dirige a él. La transcripción puede escribir el nombre "
    "como {aliases}.\n"
    "SI: «{name}, ¿qué hora es?», «oye, ¿qué opinas tú, {name}?», «¿me oyes, {name}?»\n"
    "NO: «le pregunté a {name} por el tiempo», «{name} es muy lento», «¿has probado {name}?»\n"
    "La transcripción suele omitir la coma tras el nombre: «{name} abre X» o «{name} inicia X» "
    "al principio de la frase es una orden («{name}, abre X»), no una descripción. Un saludo o "
    "llamada con el nombre («oye {name}», «hola {name}») también se dirige a él.\n"
    "SI: «{name} abre la última sesión», «{name} recupera lo de ayer», «oye {name}»\n"
    "Responde solo SI o NO."
)


def create(
    name: str, aliases, provider: str, model: str | None
) -> Callable[[str], Awaitable[bool | None]] | None:
    """The async classifier on the voice brain's provider and model, or None when that provider
    has no credentials or is `acp` (the rule decides alone)."""
    from eurus.adapters.livekit.factory import build_llm, provider_available

    if not provider_available(provider):
        return None
    from livekit.agents import APIConnectOptions, llm

    system = SYSTEM.format(name=name, aliases=", ".join(aliases) or name)
    options = APIConnectOptions(max_retry=0, timeout=TIMEOUT_SECONDS)
    brain = None  # built on the first call: build_llm is async

    async def ask(text: str) -> str:
        nonlocal brain
        brain = brain or await build_llm(provider, model)
        ctx = llm.ChatContext()
        ctx.add_message(role="system", content=system)
        ctx.add_message(role="user", content=text)
        answer = ""
        async with brain.chat(chat_ctx=ctx, conn_options=options) as stream:
            async for chunk in stream:
                if chunk.delta and chunk.delta.content:
                    answer += chunk.delta.content
        return answer.strip()

    async def classify(text: str) -> bool | None:
        start = time.monotonic()
        try:
            answer = await asyncio.wait_for(ask(text), TIMEOUT_SECONDS)
        except Exception as exc:  # network, timeout, quota: the rule takes over
            logger.warning("Wake address | falla el clasificador ({}); decide la regla", exc)
            return None
        ms = round((time.monotonic() - start) * 1000)
        logger.debug("Wake address | {} | {} ms | {}", answer, ms, text)
        return answer.upper().startswith("S") if answer else None

    return classify
