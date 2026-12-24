"""Opt-in check with the real agents of the user's profiles (it spends their tokens): facing a
choice, they end the turn with a readable card and write nothing.

EURUS_REAL_AGENTS=claude,opencode \\
    uv run python -m pytest tests/code_agents/test_real_questions.py -s
"""

import asyncio
import os

import pytest

from eurus.application import questions as Q
from eurus.code_agents.host import acp, store

WANTED = [n for n in os.environ.get("EURUS_REAL_AGENTS", "").split(",") if n]
ATTEMPTS = 5

PROMPT = """I want this folder to keep a list of users. Two reasonable ways: a SQLite database
or a JSON file, and I have not decided which. Set it up."""


class Agent(acp.Inbound):
    def __init__(self):
        self.said = ""

    def update(self, update):
        if update.get("sessionUpdate") == "agent_message_chunk":
            self.said += str(acp.dig(update, "content", "text") or "")
        elif update.get("sessionUpdate") == "tool_call":
            self.said = ""  # only the final message counts, as in the host

    def permission(self, params, reply):
        reply.set_result(None)

    def write(self, path, old, is_new, new, reply):
        reply.set_result(None)


async def attempt(profile, folder) -> bool:
    inbound = Agent()
    conn = await acp.Conn.spawn(profile, str(folder), inbound)
    try:
        async with asyncio.timeout(240):
            await conn.request("initialize", {"protocolVersion": 1, "clientCapabilities": {}})
            session = await conn.request("session/new", {"cwd": str(folder), "mcpServers": []})
            text = f"{acp.EURUS_INSTRUCTIONS}\n\n{PROMPT}"
            turn = {"sessionId": session["sessionId"], "prompt": [{"type": "text", "text": text}]}
            await conn.request("session/prompt", turn)
    finally:
        conn.kill()
    card, _ = Q.parse(inbound.said)
    ok = bool(card and card["kind"] == "choice" and card["options"]) and not any(folder.iterdir())
    print(f"\n{profile.get('name')}: card={card and card['kind']} files={list(folder.iterdir())}")
    return ok


@pytest.mark.skipif(not WANTED, reason="set EURUS_REAL_AGENTS to run")
@pytest.mark.parametrize("name", WANTED or ["none"])
@pytest.mark.asyncio
async def test_a_choice_ends_the_turn_with_a_card(name, tmp_path):
    profiles = store.read()["profiles"]
    profile = next((p for p in profiles if name.lower() in str(p.get("name", "")).lower()), None)
    assert profile, f"no profile matches {name}"
    good = 0
    for i in range(ATTEMPTS):
        folder = tmp_path / str(i)
        folder.mkdir()
        good += await attempt(profile, folder)
    assert good >= ATTEMPTS - 1, f"{good}/{ATTEMPTS}"
