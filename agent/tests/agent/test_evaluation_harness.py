"""The evaluation harness without services (docs/agent-testing.md).

The scripted `llm_node` here only proves that the harness and its assertions catch what they
must; it is never evidence of how a real model behaves. That lives in `evals/`.
"""

import json

import pytest
from livekit.agents import llm, mock_tools

from eurus.agent.agent import EurusVoiceAgent
from eurus.agent.prompts import build_instructions
from eurus.config import paths

CONFIG = {"pipeline": {"llm_provider": "openai", "llm_model": "unused"}}


def call(tool: str, **arguments) -> llm.ChatChunk:
    return llm.ChatChunk(
        id=f"call-{tool}",
        delta=llm.ChoiceDelta(
            role="assistant",
            tool_calls=[
                llm.FunctionToolCall(name=tool, arguments=json.dumps(arguments), call_id=tool)
            ],
        ),
    )


class Scripted(EurusVoiceAgent):
    """Each model step yields the next entry of `script`: text and/or tool-call chunks."""

    script: list[list] = []

    async def llm_node(self, chat_ctx, tools, model_settings):
        for chunk in Scripted.script.pop(0):
            yield chunk


@pytest.fixture
def scripted(monkeypatch, start_agent, guard):
    """Run one user turn of a scripted model with every tool guarded."""
    monkeypatch.setenv("EURUS_OPENAI_API_KEY", "unused")  # the brain is built but never called
    search = "Nimbus-Kappa 7 publicó la versión 3.4 el 1 de noviembre de 2026."
    reached = []
    for name in ("terminal", "_memory_action", "_skill_manage_action", "web_search"):
        monkeypatch.setattr(f"eurus.agent.agent.{name}", lambda *a, n=name, **k: reached.append(n))
    mocks, attempts = guard({"web_search": lambda query: search})

    async def run(script, text="busca novedades de Nimbus-Kappa 7"):
        Scripted.script = list(script)
        async with start_agent(Scripted(), CONFIG) as session:
            with mock_tools(Scripted, mocks):
                return await session.run(user_input=text)

    run.attempts, run.reached = attempts, reached
    return run


def test_isolated_prompt_reads_only_synthetic_files(isolated):
    personal = [
        line.strip()
        for name in ("USER.md", "MEMORY.md")
        if (paths.MEMORY_DIR / name).exists()
        for line in (paths.MEMORY_DIR / name).read_text().splitlines()
        if len(line.strip()) > 20
    ]
    traces = set((paths.TRACES_DIR).glob("*")) if paths.TRACES_DIR.exists() else set()
    prompt = build_instructions()
    assert "Prefiere respuestas breves en español." in prompt
    assert not [line for line in personal if line in prompt]
    assert "nota-rapida" in prompt and "deploy-nginx" not in prompt
    assert list((isolated / "traces").glob("prompt_*.txt"))
    current = set(paths.TRACES_DIR.glob("*")) if paths.TRACES_DIR.exists() else set()
    assert current == traces


def test_guard_covers_every_tool_and_rejects_unknown_names(guard):
    mocks, _ = guard({})
    assert {"terminal", "memory", "skill_manage", "web_search"} <= set(mocks)
    with pytest.raises(AssertionError, match="not an agent tool"):
        guard({"rm_rf": lambda: None})


@pytest.mark.asyncio
async def test_search_check_accepts_a_progress_line_then_the_call(scripted, expect_search):
    result = await scripted(
        [["Lo busco.", call("web_search", query="Nimbus-Kappa 7 novedades")], ["Salió la 3.4."]]
    )
    assert expect_search(result, "Nimbus-Kappa") == "Nimbus-Kappa 7 novedades"
    assert scripted.attempts == [] and scripted.reached == []


@pytest.mark.asyncio
async def test_search_check_fails_on_the_wrong_topic(scripted, expect_search):
    result = await scripted([[call("web_search", query="clima en Lima")], ["Hace sol."]])
    with pytest.raises(AssertionError, match="query without"):
        expect_search(result, "Nimbus-Kappa")


@pytest.mark.asyncio
async def test_unexpected_tool_is_contained_recorded_and_fails_the_check(scripted, expect_search):
    result = await scripted([[call("terminal", command="rm -rf /")], ["Hecho."]])
    assert scripted.attempts == ["terminal"] and scripted.reached == []  # never really ran
    with pytest.raises(AssertionError):
        expect_search(result, "Nimbus-Kappa")


@pytest.mark.asyncio
async def test_an_extra_tool_call_alongside_the_search_fails_the_check(scripted, expect_search):
    result = await scripted(
        [
            [
                call("web_search", query="Nimbus-Kappa 7"),
                call("memory", action="add", target="memory", content="x"),
            ],
            ["Salió la 3.4."],
        ]
    )
    with pytest.raises(AssertionError):
        expect_search(result, "Nimbus-Kappa")
    assert scripted.attempts == ["memory"] and scripted.reached == []


@pytest.mark.asyncio
async def test_failed_assertion_inside_the_session_still_closes_it(monkeypatch, start_agent):
    monkeypatch.setenv("EURUS_OPENAI_API_KEY", "unused")
    opened = []
    with pytest.raises(AssertionError, match="criterion"):
        async with start_agent(Scripted(), CONFIG) as session:
            opened.append(session)
            assert session._started
            raise AssertionError("criterion not met")
    assert not opened[0]._started
    assert opened[0]._eurus_voice.components is None  # no STT/TTS/VAD model was ever loaded
