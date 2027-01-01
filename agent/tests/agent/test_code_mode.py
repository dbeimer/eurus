"""Code mode (add-tool-scripts): `script_run` and its guidance exist only with it on; the
`settings` tool flips it in the same turn and the switch guidance is always there."""

import json

import pytest

from eurus.agent.agent import EurusVoiceAgent
from eurus.agent.prompts import build_instructions
from eurus.application import settings_registry
from eurus.config.settings import tool_scripts_options
from eurus.tools.settings_tool import settings as _settings_action

SWITCHES = "## Your own settings (settings)"
SCRIPTS = "## Scripts (code mode is on)"


def _agent(enabled: bool) -> EurusVoiceAgent:
    return EurusVoiceAgent(tool_scripts=tool_scripts_options({"enabled": enabled}))


def test_off_by_default_no_tool_no_guidance():
    agent = EurusVoiceAgent()
    assert "script_run" not in agent.candidates()
    assert "script_run" not in {t.id for t in agent.tools}
    assert SCRIPTS not in agent._instructions
    assert "settings" in agent.candidates()


def test_on_publishes_the_tool_and_guidance():
    agent = _agent(True)
    assert "script_run" in agent.candidates()
    assert "script_run" in {t.id for t in agent.tools}
    assert SCRIPTS in agent._instructions


@pytest.mark.parametrize("flag", [False, True])
def test_build_instructions_guidance_by_flag(flag):
    text = build_instructions(tool_scripts=flag)
    assert (SCRIPTS in text) is flag
    assert SWITCHES in text  # the switch guidance does not depend on the mode


@pytest.mark.asyncio
async def test_settings_set_publishes_and_withdraws_in_the_same_turn():
    agent = EurusVoiceAgent()
    await agent.rebuild()
    assert "script_run" not in {t.id for t in agent.tools}

    out = await _settings_action(None, "set", "tool_scripts.enabled", "true")
    on = json.loads(out)
    assert (on["old"], on["new"]) == (False, True)
    assert "script_run" in {t.id for t in agent.tools}
    assert SCRIPTS in agent._instructions

    await settings_registry.set("tool_scripts.enabled", False)
    assert "script_run" not in {t.id for t in agent.tools}
    assert SCRIPTS not in agent._instructions


def test_scripts_api_sees_only_published_tools_without_script_run():
    agent = _agent(True)
    assert "script_run" in agent.published()  # candidate; the API's `exclude` hides it
    assert tool_scripts_options({})["exclude"].count("script_run") == 1
