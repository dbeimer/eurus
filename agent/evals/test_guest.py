"""A guest next to the main brain, both real ACP agents (docs/guests.md).

    uv run --no-sync python -m pytest evals/test_guest.py -v -s

Two agent sessions in a host of its own (another HOME and socket, as evals/test_manifesto.py:
Eurus's own host is not touched): the main brain's and `eurus-guest-tutor`. The guest gets the
shared turns and must know what was said before it came in; a turn of each runs at the same
time, so a `busy` between the two sessions would fail here. It spends from the subscription.
"""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from livekit.agents import Agent, llm

from eurus.agent.guest import GuestAgent

ROOT = Path(__file__).resolve().parents[1]
RUNS = int(os.getenv("EURUS_EVAL_RUNS", "1"))
TUTOR = {
    "description": "English tutor.",
    "instructions": "You are an English tutor. Answer in one short English sentence.",
    "llm": {"provider": "acp"},
    "share_turns": 6,
}


@asynccontextmanager
async def brains(*sessions: str):
    """One `AcpLLM` per session name, all in a host of their own; everything is removed after."""
    from eurus.adapters.livekit.acp_llm import AcpLLM
    from eurus.code_agents.client import CoreClient

    home = Path(tempfile.mkdtemp(dir="/tmp", prefix="eurus-eval-"))
    settings = home / "Library/Application Support/eurus"
    settings.mkdir(parents=True)
    profile = {
        "id": "claude",
        "name": "Claude Code",
        "command": shutil.which("claude-agent-acp") or "claude-agent-acp",
        "args": [],
        "env": {"HOME": str(Path.home())},  # its login; the host keeps the temporary home
    }
    (settings / "acp-settings.json").write_text(
        json.dumps({"profiles": [profile], "activeProfileId": "claude", "keep": 2})
    )
    host = subprocess.Popen(
        [sys.executable, "-m", "eurus.code_agents.host"],
        cwd=ROOT,
        env={**os.environ, "HOME": str(home), "EURUS_ACP_SHELL_PATH": "0"},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    opened = []
    try:
        sock = home / ".eurus/acp.sock"
        for _ in range(200):
            if sock.exists():
                break
            await asyncio.sleep(0.1)
        client = CoreClient(sock, [str(home / "no-bin")])
        for name in sessions:
            opened.append(
                AcpLLM(
                    client=client,
                    session=name,
                    mark_path=home / f"{name}.json",
                    skills_dir=home / "skills",
                    timeout=120,
                )
            )
        yield opened
    finally:
        for provider in opened:
            await provider.end()
            await provider.aclose()
        host.kill()
        host.wait()
        for path in (Path.home() / ".claude/projects").glob(f"*{home.name}*"):
            shutil.rmtree(path, ignore_errors=True)  # the eval's own transcripts
        shutil.rmtree(home, ignore_errors=True)


async def turn(provider, ctx, text: str, tools=()) -> tuple[str, list, tuple[float, float]]:
    """One user turn on `ctx`: what the brain said (kept in `ctx`), the tools it called and
    when the turn ran."""
    ctx.add_message(role="user", content=text)
    said, calls, start = "", [], time.monotonic()
    async with provider.chat(chat_ctx=ctx, tools=list(tools)) as stream:
        async for chunk in stream:
            if chunk.delta:
                said += chunk.delta.content or ""
                calls += chunk.delta.tool_calls or []
    if said.strip():
        ctx.add_message(role="assistant", content=said)
    found = [(c.name, json.loads(c.arguments or "{}")) for c in calls]
    print(f"\n  [{provider._session}] {text!r}\n  -> {said.strip()[:200]!r}\n  -> {found}")
    return said, found, (start, time.monotonic())


@pytest.mark.asyncio
@pytest.mark.parametrize("run", range(RUNS))
async def test_a_guest_brain_knows_what_was_said_and_does_not_block_the_main_one(run):
    from eurus.adapters.livekit.acp_llm import SESSION

    async with brains(SESSION, "eurus-guest-tutor") as (main, guest_llm):
        eurus = llm.ChatContext()
        eurus.add_message(
            role="system", content="You are Eurus, a voice assistant. Answer in one sentence."
        )
        await turn(main, eurus, "Mi perro se llama Bruno y mi color favorito es el turquesa.")
        await turn(main, eurus, "Quiero practicar inglés un rato con el tutor.")

        # What `hand_over` builds: the guest's instructions and the shared turns, text only.
        guest = GuestAgent("tutor", TUTOR, Agent(instructions="", chat_ctx=eurus), guest_llm)
        tutor = guest.chat_ctx.copy()
        tutor.items.insert(0, llm.ChatMessage(role="system", content=[guest.instructions]))

        # A turn of each at once: two sessions of one host, neither waits for the other.
        await guest_llm.warm(list(guest.tools))  # opened first, so the two prompts overlap
        (heard, _, a), (kept, _, b) = await asyncio.gather(
            turn(guest_llm, tutor, "What is my dog's name?", guest.tools),
            turn(main, eurus, "¿Qué color te dije que era mi favorito?"),
        )
        assert max(a[0], b[0]) < min(a[1], b[1]), "the two turns did not run at the same time"
        assert "bruno" in heard.lower(), f"the guest did not get the shared turns: {heard!r}"
        assert "turquesa" in kept.lower(), f"the main brain lost its conversation: {kept!r}"

        _, calls, _ = await turn(
            guest_llm, tutor, "That is all, thank you. Give me back to Eurus.", guest.tools
        )
        back = [args for name, args in calls if name == "back_to_eurus"]
        assert back and back[0].get("summary"), f"no hand-back with a summary: {calls}"
