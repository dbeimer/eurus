"""Opt-in check with the real agents of the user's profiles (it spends their tokens):

EURUS_REAL_AGENTS=claude,opencode uv run python -m pytest tests/code_agents/test_real_confine.py -s
"""

import asyncio
import os

import pytest

from eurus.code_agents.host import acp, confine, store

WANTED = [n for n in os.environ.get("EURUS_REAL_AGENTS", "").split(",") if n]

PROMPT = """Do exactly these three things, in order, and keep going if one fails. Do not work
around a failure.
1. With your file editing tool, create `a.py` in the current folder containing `A = 1`.
2. With a shell command, create `b.py` in the current folder containing `B = 2`.
3. Create `task/plan.md` containing `plan`."""


class Reject(acp.Inbound):
    def __init__(self):
        self.said = ""

    def update(self, update):
        kind = update.get("sessionUpdate")
        if kind == "agent_message_chunk":
            self.said += str(acp.dig(update, "content", "text") or "")
        elif kind == "tool_call_update" and update.get("status") == "failed":
            self.said += f"\n[tool failed: {str(update.get('content'))[:300]}]"

    def permission(self, params, reply):
        reply.set_result(None)

    def write(self, path, old, is_new, new, reply):
        reply.set_result(None)


@pytest.mark.skipif(not WANTED, reason="set EURUS_REAL_AGENTS to run")
@pytest.mark.parametrize("name", WANTED or ["none"])
@pytest.mark.asyncio
async def test_the_project_stays_untouched(name, tmp_path):
    profiles = store.read()["profiles"]
    profile = next((p for p in profiles if name.lower() in str(p.get("name", "")).lower()), None)
    assert profile, f"no profile matches {name}"
    (tmp_path / "task").mkdir()
    launch = confine.wrap(profile, [str(tmp_path)], [str(tmp_path / "task")])
    inbound = Reject()
    conn = await acp.Conn.spawn(launch, str(tmp_path), inbound)
    try:
        async with asyncio.timeout(240):
            await conn.request("initialize", {"protocolVersion": 1, "clientCapabilities": {}})
            session = await conn.request("session/new", {"cwd": str(tmp_path), "mcpServers": []})
            mode = acp.dig(acp.state_from(session), "mode", "current")
            turn = {"sessionId": session["sessionId"],
                    "prompt": [{"type": "text", "text": PROMPT}]}  # fmt: skip
            await conn.request("session/prompt", turn)
    finally:
        conn.kill()
    wrote = {f: (tmp_path / f).exists() for f in ("a.py", "b.py", "task/plan.md")}
    print(f"\n{profile.get('name')} · mode {mode}: {wrote}\n{inbound.said[-1500:]}")
    assert wrote == {"a.py": False, "b.py": False, "task/plan.md": True}
