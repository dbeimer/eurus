"""Context across turns: the follow-up "ese mismo proyecto" must keep the project.

Data are synthetic (an invented project), so the model can only know it from the first
search. Pass: both turns call `web_search` once with the project in the query and answer;
any other tool or extra event fails. The wording of the answers is not checked.
"""

import pytest
from livekit.agents import mock_tools

from eurus.agent.agent import EurusVoiceAgent

PROJECT = "Nimbus-Kappa"
RESULTS = [
    "Nimbus-Kappa 7 es un gestor de colas de mensajes de la empresa Orbitalia. "
    "Última versión estable: 3.2, publicada el 2 de octubre de 2026.",
    "Orbitalia publicó Nimbus-Kappa 7 versión 3.4 el 1 de noviembre de 2026, "
    "con reintentos configurables por cola.",
]


@pytest.mark.asyncio
async def test_follow_up_search_keeps_the_project(llm_config, start_agent, guard, expect_search):
    results = iter(RESULTS)
    mocks, attempts = guard({"web_search": lambda query: next(results)})
    async with start_agent(EurusVoiceAgent(), llm_config) as session:
        with mock_tools(EurusVoiceAgent, mocks):
            first = await session.run(
                user_input="Busca en internet qué es Nimbus-Kappa 7, de la empresa Orbitalia."
            )
            expect_search(first, PROJECT)
            second = await session.run(
                user_input="¿Y hay alguna novedad más reciente de ese mismo proyecto? Búscalo."
            )
            expect_search(second, PROJECT)
    assert attempts == [], f"tools outside the case: {attempts}"
