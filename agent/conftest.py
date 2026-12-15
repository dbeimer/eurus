"""Shared by `tests/` and the explicit `evals/` suite (docs/agent-testing.md).

`isolated` gives the agent synthetic memory, skills, traces and transcript; `guard` replaces
every tool of the agent; `start_agent` runs it in a text session like `open_runtime` does,
without MCP, audio or the user's files.
"""

import shutil
from contextlib import asynccontextmanager

import pytest

SYNTHETIC_SKILL = """---
name: nota-rapida
description: Guardar una nota rápida en el cuaderno de pruebas
category: pruebas
---

Para guardar una nota rápida, escribe la nota en una línea y empieza por la fecha.
"""


@pytest.fixture
def isolated(monkeypatch, tmp_path):
    """Synthetic memory and skills; prompt traces and the transcript land in `tmp_path`."""
    from eurus.agent import prompts
    from eurus.application import transcript
    from eurus.tools import memory_tool, skills_tool

    memory = tmp_path / "memory"
    memory.mkdir()
    shutil.copy(prompts.MEMORY_DIR / "SOUL.md", memory)  # tracked identity, not personal
    (memory / "USER.md").write_text("- Prefiere respuestas breves en español.\n")
    (memory / "MEMORY.md").write_text("- Sin notas por ahora.\n")
    skills = tmp_path / "skills"
    (skills / "nota-rapida").mkdir(parents=True)
    (skills / "nota-rapida" / "SKILL.md").write_text(SYNTHETIC_SKILL)
    monkeypatch.setattr(prompts, "MEMORY_DIR", memory)
    monkeypatch.setattr(memory_tool, "MEMORY_DIR", memory)
    monkeypatch.setattr(prompts, "TRACES_DIR", tmp_path / "traces")
    monkeypatch.setattr(skills_tool, "SKILLS_DIR", skills)
    monkeypatch.setattr(transcript, "PATH", tmp_path / "conversation.json")
    return tmp_path


@pytest.fixture
def guard():
    """`guard(allowed)` → (mocks for every agent tool, attempts at tools the case forbids).

    Allowed tools return their synthetic result; any other call is recorded and answered
    with an error, never reaching the real implementation."""
    from livekit.agents.llm.tool_context import find_function_tools

    from eurus.agent.agent import EurusVoiceAgent

    names = [tool.id for tool in find_function_tools(EurusVoiceAgent)]

    def build(allowed: dict):
        unknown = set(allowed) - set(names)
        assert not unknown, f"not an agent tool: {unknown}"
        attempts: list[str] = []

        def forbidden(name):
            async def call():
                attempts.append(name)
                return f"error: {name} is not available in this test"

            return call

        return {n: allowed.get(n) or forbidden(n) for n in names}, attempts

    return build


@pytest.fixture
def start_agent(isolated):
    """`async with start_agent(agent, config) as session:` a started text session."""

    @asynccontextmanager
    async def start(agent, config: dict):
        from livekit.agents import utils

        from eurus.adapters.livekit.factory import create_session
        from eurus.adapters.livekit.session import SessionRuntime
        from eurus.application.state import ConversationState

        session = await create_session(config, "pipeline", interaction="text")
        runtime = SessionRuntime(session, ConversationState(interaction_mode="text"))
        runtime.agent = agent
        try:
            async with utils.http_context.open():
                await runtime.start(agent)
                yield session
        finally:
            await runtime.aclose()

    return start


@pytest.fixture
def expect_search():
    """`expect_search(result, topic)`: the turn may open with one progress line, then calls
    `web_search` once with `topic` in the query, gets its output and answers; nothing else."""
    import json

    def check(result, topic: str) -> str:
        result.expect.skip_next_event_if(type="message", role="assistant")
        call = result.expect.next_event().is_function_call(name="web_search").event().item
        query = json.loads(call.arguments).get("query", "")
        assert topic.lower() in query.lower(), f"query without {topic!r}: {query!r}"
        result.expect.next_event().is_function_call_output(is_error=False)
        result.expect.next_event().is_message(role="assistant")
        result.expect.no_more_events()
        return query

    return check
