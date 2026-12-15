import json

import pytest

from eurus.application import settings_registry as registry
from eurus.config import paths


@pytest.fixture
def bound():
    applied = []

    async def apply(value):
        applied.append(value)

    registry.bind("tool_scripts.enabled", False, apply)
    return applied


@pytest.mark.asyncio
async def test_set_valid_applies_persists_and_reports_old(bound):
    result = await registry.set("tool_scripts.enabled", True)
    assert result == {"ok": True, "key": "tool_scripts.enabled", "old": False, "new": True}
    assert bound == [True]
    assert registry.current("tool_scripts.enabled") is True
    assert json.loads(paths.SETTINGS_OVERLAY_PATH.read_text()) == {"tool_scripts.enabled": True}


@pytest.mark.asyncio
async def test_string_booleans_are_coerced(bound):
    assert (await registry.set("tool_scripts.enabled", "true"))["new"] is True


@pytest.mark.asyncio
async def test_invalid_value_changes_nothing(bound):
    result = await registry.set("tool_scripts.enabled", "quizás")
    assert result["code"] == "invalid_value" and "accepts" in result
    assert bound == [] and not paths.SETTINGS_OVERLAY_PATH.exists()


@pytest.mark.asyncio
async def test_unknown_setting_lists_registered_keys():
    result = await registry.set("mcp.servers.filesystem.enabled", True)
    assert result["code"] == "unknown_setting"
    assert "tool_scripts.enabled" in result["available"]


def test_registry_has_the_three_switches():
    assert {"tool_scripts.enabled", "code_agents.auto_reply", "reading.auto_resume"} <= set(
        registry.SWITCHES
    )


def test_read_file_and_listing_source():
    paths.SETTINGS_OVERLAY_PATH.write_text('{"code_agents.auto_reply": false}')
    assert registry.read() == {"code_agents.auto_reply": False}
    rows = {r["key"]: r for r in registry.listing()}
    assert rows["code_agents.auto_reply"]["source"] == "voz"
    assert rows["reading.auto_resume"]["source"] == "yaml"
