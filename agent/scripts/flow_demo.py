"""Demo de punta a punta del motor de flujos con el flujo goal, el ejecutor llm y el juez de
Anthropic directo (necesita EURUS_ANTHROPIC_API_KEY en .env). Desde eurus-agent/:

    uv run --no-sync python scripts/flow_demo.py

Usa eurus/flows/goal/FLOW.md cambiando su etapa a ``run: llm`` (claude-haiku-5-5). La meta pide
un dato que solo tiene el usuario, así que el juez bloquea y la ejecución queda en pausa; el
script te pide el dato (Enter usa uno de ejemplo), reanuda y el agente avanza un criterio por
turno con continuaciones hasta que el juez da todo por cumplido. No usa voz, ACP ni shell.
"""

import asyncio
import os
import sys
import tempfile

from dotenv import load_dotenv

from eurus.adapters import flow_file
from eurus.adapters.livekit.flow_rpc import FlowEngine
from eurus.adapters.livekit.llm_text import complete
from eurus.application import flows as F
from eurus.config.paths import FLOWS_DIR, PROJECT_DIR

MODEL = "claude-haiku-5-5"
OBJECTIVE = (
    "Redacta el correo de bienvenida para un cliente nuevo de Acme. Trabaja un solo "
    "criterio por turno y enseña el correo completo cada vez. No inventes datos ni uses "
    "marcadores como [Nombre]: si te falta un dato del cliente, pídelo y detente."
)
CRITERIA = [
    "el saludo usa el nombre real del cliente",
    "menciona la fecha y la hora de la reunión de inicio",
    "cierra con la firma de Ana Pérez, Acme S.A.C.",
]
EXAMPLE_ANSWER = "El cliente se llama Ana Torres; la reunión es el lunes 30 de noviembre, 10:00."


async def show(llm, ctx):
    text = await complete(llm, ctx)
    who = "juez" if ctx.items and ctx.items[0].role == "system" else "agente"
    print(f"\n[{who}] {text}")
    return text


async def main() -> None:
    load_dotenv(PROJECT_DIR / ".env")
    if not os.environ.get("EURUS_ANTHROPIC_API_KEY"):
        sys.exit("Falta EURUS_ANTHROPIC_API_KEY en .env")
    flow, errors = flow_file.parse((FLOWS_DIR / "goal/FLOW.md").read_text())
    assert flow and not errors, errors
    stage = flow.stages["work"]
    stage.run, stage.provider, stage.model, stage.max_turns = "llm", "anthropic", MODEL, 6
    flow.judge = {"provider": "anthropic", "model": MODEL}

    engine = FlowEngine(complete=show, on_notice=lambda run, text: print(f"\n>>> {text}"))
    inputs = {"objective": OBJECTIVE, "criteria": CRITERIA}
    run = await engine.launch(flow, inputs, cwd=tempfile.gettempdir())
    print(f"Ejecución {run.id} lanzada.")
    while True:
        await engine.wait(run.id)
        print(f"[nota] {F.note(run)}")
        if run.status != "paused" or run.reason.startswith("presupuesto"):
            break
        try:
            answer = input(f"\nDato para el agente (Enter = «{EXAMPLE_ANSWER}»): ").strip()
        except EOFError:
            answer = ""
        await engine.resume(run.id, answer or EXAMPLE_ANSWER)
    print("\n" + F.summary(run))


if __name__ == "__main__":
    asyncio.run(main())
