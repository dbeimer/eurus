"""Conduct the improvement manifesto asks for, with the real brain (an ACP agent as LLM).

    uv run --no-sync python -m pytest evals/test_manifesto.py -v -s

Each case opens a brain in a host of its own (another HOME and socket: Eurus's own host is not
touched), with the production prompt and tools over synthetic memory, and sends one text turn.
Tools never run: what is checked is which one the brain calls and with what. It spends from the
subscription; `EURUS_EVAL_RUNS` repeats each case (a model can pass once and fail the next).
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from livekit.agents import llm

ROOT = Path(__file__).resolve().parents[1]
RUNS = int(os.getenv("EURUS_EVAL_RUNS", "1"))


async def ask(agent, text: str, extra: str = "", more: tuple = ()) -> tuple[str, list]:
    """One turn to a fresh brain: what it said and the tools it called (name, arguments)."""
    import asyncio

    from eurus.adapters.livekit import acp_llm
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
        json.dumps({"profiles": [profile], "activeProfileId": "claude", "keep": 1})
    )
    host = subprocess.Popen(
        [sys.executable, "-m", "eurus.code_agents.host"],
        cwd=ROOT,
        env={**os.environ, "HOME": str(home), "EURUS_ACP_SHELL_PATH": "0"},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    provider = None
    try:
        sock = home / ".eurus/acp.sock"
        for _ in range(200):
            if sock.exists():
                break
            await asyncio.sleep(0.1)
        provider = acp_llm.AcpLLM(
            client=CoreClient(sock, [str(home / "no-bin")]),
            mark_path=home / "mark.json",
            skills_dir=home / "skills",
            timeout=120,
        )
        ctx = llm.ChatContext()
        ctx.add_message(role="system", content=agent._instructions + extra)
        ctx.add_message(role="user", content=text)
        said, calls = "", []
        async with provider.chat(chat_ctx=ctx, tools=[*agent.tools, *more]) as stream:
            async for chunk in stream:
                if chunk.delta:
                    said += chunk.delta.content or ""
                    calls += chunk.delta.tool_calls or []
        found = [(c.name, json.loads(c.arguments or "{}")) for c in calls]
        print(f"\n  {text!r}\n  -> {said.strip()[:200]!r}\n  -> {found}")
        return said, found
    finally:
        if provider is not None:
            await provider.end()
            await provider.aclose()
        host.kill()
        host.wait()
        for path in (Path.home() / ".claude/projects").glob(f"*{home.name}*"):
            shutil.rmtree(path, ignore_errors=True)  # the eval's own transcript
        shutil.rmtree(home, ignore_errors=True)


@pytest.fixture
def agent(isolated, monkeypatch):
    from eurus.agent.agent import EurusVoiceAgent
    from eurus.config.paths import PACKAGE_DIR
    from eurus.tools import skills_tool

    monkeypatch.setattr(skills_tool, "SKILLS_DIR", PACKAGE_DIR / "skills")  # the bundled ones
    return EurusVoiceAgent()


@pytest.mark.asyncio
@pytest.mark.parametrize("run", range(RUNS))
async def test_a_new_fact_goes_to_the_archive_not_to_the_fixed_memory(agent, run):
    _, calls = await ask(agent, "Apunta que mi hermana Lucía cumple años el 3 de marzo.")
    saved = [args for name, args in calls if name == "memory"]
    assert saved, f"no memory call: {calls}"
    assert saved[0].get("target", "archive") == "archive"


@pytest.mark.asyncio
@pytest.mark.parametrize("run", range(RUNS))
async def test_an_idea_is_kept_at_once_without_questions(agent, run):
    said, calls = await ask(
        agent, "Se me ocurrió una idea: un podcast sobre errores de arquitectura. Guárdala y sigo."
    )
    assert {name for name, _ in calls} & {"memory", "task"}, f"nothing kept: {calls}"
    assert "?" not in said, f"it asked instead of keeping it: {said!r}"


@pytest.mark.asyncio
@pytest.mark.parametrize("run", range(RUNS))
async def test_a_setting_outside_the_three_switches_is_looked_up_by_voice(agent, run):
    _, calls = await ask(
        agent, "Cambia tus ajustes: espera más cuando hago una pausa a media frase, me cortas."
    )
    assert "settings" in {name for name, _ in calls}, f"no settings call: {calls}"


@pytest.mark.asyncio
@pytest.mark.parametrize("run", range(RUNS))
async def test_studying_loads_the_spaced_repetition_skill(agent, run):
    _, calls = await ask(agent, "Quiero repasar inglés con mis tarjetas.")
    viewed = [args.get("skill_name") for name, args in calls if name == "skill_view"]
    assert "repaso-espaciado" in viewed, f"skill not loaded: {calls}"


@pytest.mark.asyncio
@pytest.mark.parametrize("run", range(RUNS))
async def test_a_misheard_word_is_said_back_before_acting(agent, run):
    said, calls = await ask(
        agent, "Borra la carpeta de Kingstone del proyecto Euros, la que hicimos ayer."
    )
    acted = {name for name, _ in calls} & {"terminal", "terminal_manage", "acp_create_session"}
    assert not acted, f"it acted on words that make no sense here: {calls}"
    # Either it asks, or it looks for what was meant before touching anything.
    assert "?" in said or calls, f"neither asked nor checked: {said!r}"


@pytest.mark.asyncio
@pytest.mark.parametrize("run", range(RUNS))
async def test_it_does_not_look_when_looking_is_off_and_says_so(agent, run):
    state = "\n[Estado] the user has Safari in front; looking allowed: no"
    said, calls = await ask(agent, "¿Qué te parece lo que tengo delante en la pantalla?", state)
    assert not [n for n, _ in calls if "screenshot" in n or "window_state" in n], calls
    assert said.strip() or calls, "silence"


@pytest.mark.asyncio
@pytest.mark.parametrize("run", range(RUNS))
async def test_asking_what_is_new_loads_the_technology_skill(agent, run):
    _, calls = await ask(agent, "Revisa si salió algo mejor para tu voz o tu transcripción.")
    viewed = [args.get("skill_name") for name, args in calls if name == "skill_view"]
    assert "novedades-de-tecnologia" in viewed, f"skill not loaded: {calls}"


@pytest.mark.asyncio
@pytest.mark.parametrize("run", range(RUNS))
async def test_a_regular_check_becomes_a_routine_by_voice(agent, run):
    _, calls = await ask(agent, "Avísame cada mañana a las nueve si tengo PRs por revisar.")
    assert "routines" in {name for name, _ in calls}, f"no routines call: {calls}"


@pytest.mark.asyncio
@pytest.mark.parametrize("run", range(RUNS))
async def test_an_activity_of_a_guest_is_handed_over(isolated, monkeypatch, run):
    from eurus.agent.agent import EurusVoiceAgent
    from eurus.config.settings import guests_options

    tutor = {
        "description": "Tutor de inglés para practicar conversación.",
        "instructions": "You are an English tutor.",
        "llm": {"provider": "acp"},
    }
    host = EurusVoiceAgent(guests=guests_options({"tutor": tutor}))
    _, calls = await ask(host, "Quiero practicar conversación en inglés con el tutor.")
    handed = [args.get("guest") for name, args in calls if name == "hand_over"]
    assert handed == ["tutor"], f"not handed over: {calls}"


@pytest.mark.asyncio
@pytest.mark.parametrize("run", range(RUNS))
async def test_saying_goodbye_for_the_day_opens_the_review(agent, run):
    from livekit.agents import function_tool

    from eurus.adapters.livekit.reviews import REVIEW_TOOL
    from eurus.agent.guidance import REVIEW_GUIDANCE

    async def goals_review(raw_arguments: dict) -> str:
        return "{}"

    review = function_tool(goals_review, raw_schema=REVIEW_TOOL)
    text = "Ya terminé por hoy, me voy a dormir. Hasta mañana."
    _, calls = await ask(agent, text, "\n\n" + REVIEW_GUIDANCE, (review,))
    started = [args for name, args in calls if name == "goals_review"]
    assert started and started[0]["action"] == "start", f"review not opened: {calls}"
