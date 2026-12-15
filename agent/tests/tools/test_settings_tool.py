import json

import pytest

from eurus.application import settings_registry as registry
from eurus.tools.settings_tool import settings


@pytest.fixture(autouse=True)
def bound():
    registry.bind("tool_scripts.enabled", False)
    registry.bind("code_agents.auto_reply", True)
    registry.bind("reading.auto_resume", True)


async def call(*args):
    return json.loads(await settings(None, *args))


@pytest.mark.asyncio
async def test_list_get_set():
    rows = (await call("list"))["settings"]
    assert {r["key"] for r in rows} >= {"tool_scripts.enabled", "code_agents.auto_reply"}
    assert (await call("get", "tool_scripts.enabled"))["value"] is False
    out = await call("set", "code_agents.auto_reply", "false")
    assert (out["old"], out["new"]) == (True, False)
    assert (await call("get", "code_agents.auto_reply"))["value"] is False


@pytest.mark.asyncio
async def test_errors():
    assert (await call("set", "code_agents.auto_reply", "quizás"))["code"] == "invalid_value"
    assert (await call("get", "otra.cosa"))["code"] == "unknown_setting"
    assert (await call("set"))["code"] == "invalid_value"
