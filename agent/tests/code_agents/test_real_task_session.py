"""Opt-in check with a real agent doing a real task (it spends its tokens): the task session
leaves `resumen.md` and `plan.md` and does not touch the code.

EURUS_REAL_AGENTS=claude uv run python -m pytest tests/code_agents/test_real_task_session.py -s
"""

import asyncio
import os
import time

import pytest

from eurus.adapters.livekit.task_rpc import TASK_INSTRUCTIONS
from eurus.application import questions as Q
from eurus.code_agents.host import acp, confine, store

WANTED = [n for n in os.environ.get("EURUS_REAL_AGENTS", "").split(",") if n]

CODE = """def login(users, name, password):
    stored = users.get(name, "")
    return password == stored
"""
TASK = "El login deja entrar a usuarios que no existen si la contraseña va vacía."
YES = "Aceptado el plan. Deja los documentos de la tarea (resumen, plan y checklist)."


class Agent(acp.Inbound):
    def __init__(self):
        self.said, self.used = "", {}

    def update(self, update):
        kind = update.get("sessionUpdate")
        if kind == "agent_message_chunk":
            self.said += str(acp.dig(update, "content", "text") or "")
        elif kind == "tool_call":
            self.said = ""
        elif kind == "usage_update":
            self.used = {k: update.get(k) for k in ("used", "cost")}

    def permission(self, params, reply):
        allow = [o for o in params.get("options", []) if str(o.get("kind")).startswith("allow")]
        reply.set_result(allow[0]["optionId"] if allow else None)

    def write(self, path, old, is_new, new, reply):
        reply.set_result(None)


@pytest.mark.skipif(not WANTED, reason="set EURUS_REAL_AGENTS to run")
@pytest.mark.parametrize("name", WANTED or ["none"])
@pytest.mark.asyncio
async def test_a_task_session_documents_and_leaves_the_code(name, tmp_path):
    profiles = store.read()["profiles"]
    profile = next((p for p in profiles if name.lower() in str(p.get("name", "")).lower()), None)
    assert profile, f"no profile matches {name}"
    folder = tmp_path / "tareas" / "login"
    folder.mkdir(parents=True)
    (tmp_path / "app.py").write_text(CODE)
    writable = [str(folder), str(tmp_path / "openspec")]
    message = TASK_INSTRUCTIONS.format(
        title=TASK, type="analizar", ref="demo/login",
        writable="\n".join(f"- {p}" for p in writable), folder=folder,
    )  # fmt: skip
    launch = confine.wrap(profile, [str(tmp_path)], writable)
    inbound, began, cards = Agent(), time.monotonic(), []
    conn = await acp.Conn.spawn(launch, str(tmp_path), inbound)
    try:
        async with asyncio.timeout(480):
            await conn.request("initialize", {"protocolVersion": 1, "clientCapabilities": {}})
            session = await conn.request("session/new", {"cwd": str(tmp_path), "mcpServers": []})
            text = f"{acp.EURUS_INSTRUCTIONS}\n\n{message}"
            for _ in range(3):
                inbound.said = ""
                turn = {"sessionId": session["sessionId"],
                        "prompt": [{"type": "text", "text": text}]}  # fmt: skip
                await conn.request("session/prompt", turn)
                card, _ = Q.parse(inbound.said)
                cards.append(card and card["kind"])
                if (folder / "resumen.md").exists() and (folder / "plan.md").exists():
                    break
                text = YES
    finally:
        conn.kill()
    docs = sorted(p.name for p in folder.iterdir())
    took = time.monotonic() - began
    print(f"\n{profile.get('name')}: cards={cards} docs={docs} {took:.0f}s {inbound.used}")
    print(inbound.said[-800:])
    assert {"resumen.md", "plan.md"} <= set(docs)
    assert (tmp_path / "app.py").read_text() == CODE
    assert {p.name for p in tmp_path.iterdir()} <= {"app.py", "tareas", "openspec", "__pycache__"}
