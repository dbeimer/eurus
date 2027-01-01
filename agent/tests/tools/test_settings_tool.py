import json

import pytest

from eurus.application import settings_registry as registry
from eurus.config.overrides import load_overrides
from eurus.config.remote import AgentConfig
from eurus.tools.settings_tool import settings


@pytest.fixture(autouse=True)
def bound():
    registry.bind("tool_scripts.enabled", False)
    registry.bind("code_agents.auto_reply", True)
    registry.bind("reading.auto_resume", True)


@pytest.fixture
def config():
    config = AgentConfig()
    config.appliers["code_agents"] = config.appliers["files"] = lambda options: None
    return config


async def call(*args, **kwargs):
    return json.loads(await settings(None, *args, **kwargs))


@pytest.mark.asyncio
async def test_without_a_worker_only_the_switches():
    rows = (await call("list"))["settings"]
    assert {r["key"] for r in rows} >= {"tool_scripts.enabled", "code_agents.auto_reply"}
    assert (await call("get", "tool_scripts.enabled"))["value"] is False
    out = await call("set", "code_agents.auto_reply", "false")
    assert (out["old"], out["new"]) == (True, False)
    assert (await call("get", "code_agents.auto_reply"))["value"] is False
    assert (await call("set", "code_agents.auto_reply", "quizás"))["code"] == "invalid_value"
    assert (await call("get", "otra.cosa"))["code"] == "unknown_setting"
    assert (await call("set"))["code"] == "invalid_value"


@pytest.mark.asyncio
async def test_list_is_short_and_a_word_searches(config):
    out = await call("list", config=config)
    assert out["sections"]["Turnos"] > 3 and "settings" not in out
    rows = (await call("list", "activacion", config=config))["settings"]  # no accent needed
    assert "pipeline.wake_word.enabled" in {r["key"] for r in rows} and len(rows) <= 15
    assert all({"key", "description", "value"} <= r.keys() for r in rows)
    rows = (await call("list", "auto_reply", config=config))["settings"]
    assert {r["key"]: r["value"] for r in rows}["code_agents.auto_reply"] is True
    assert (await call("list", "nadaquecoincida", config=config))["settings"] == []


@pytest.mark.asyncio
async def test_get_tells_type_limits_and_restart(config):
    out = await call("get", "code_agents.auto_reply_limit", config=config)
    assert (out["type"], out["min"], out["max"], out["needs_restart"]) == ("integer", 1, 50, False)
    out = await call("get", "voice.mode", config=config)
    assert out["needs_restart"] is True and "pipeline" in out["choices"]
    assert (await call("get", "otra.cosa", config=config))["code"] == "unknown_setting"


@pytest.mark.asyncio
async def test_set_converts_the_text_and_says_applied_or_restart(config):
    out = await call("set", "code_agents.auto_reply_limit", "3", config=config)
    assert (out["new"], out["applied"], out["needs_restart"]) == (3, True, False)
    out = await call("set", "pipeline.vad.activation_threshold", "0.6", config=config)
    assert (out["new"], out["applied"], out["needs_restart"]) == (0.6, False, True)
    got = await call("get", "pipeline.vad.activation_threshold", config=config)
    assert got["value"] == 0.6 and got["restart_pending"] is True
    out = await call("set", "bridge.aliases", "euro, eurus", config=config)
    assert out["new"] == ["euro", "eurus"]
    assert (await call("set", "screen.width", "ancho", config=config))["code"] == "invalid_value"
    assert (await call("set", "screen.width", "5", config=config))["code"] == "invalid_value"
    out = await call("reset", "code_agents.auto_reply_limit", config=config)
    assert out["ok"] and "code_agents" not in load_overrides()


@pytest.mark.asyncio
async def test_read_only_is_rejected(config):
    out = await call("set", "pipeline.macos_stt.binary_path", "/bin/sh", config=config)
    assert out["code"] == "read_only"
    assert (await call("set", "mcp.servers.filesystem.command", "sh", config=config))["ok"] is False
    assert load_overrides() == {}


@pytest.mark.asyncio
async def test_files_roots_waits_for_the_users_yes(config):
    out = await call("set", "files.roots", "/", config=config)
    assert out["code"] == "needs_confirmation" and out["new"] == ["/"]
    assert (await call("reset", "files.roots", config=config))["code"] == "needs_confirmation"
    assert load_overrides() == {}
    out = await call("set", "files.roots", "/tmp", confirmed=True, config=config)
    assert out["ok"] and load_overrides() == {"files": {"roots": ["/tmp"]}}


@pytest.mark.asyncio
async def test_switches_in_both_stores_follow_the_config(config):
    seen = []
    registry.listeners[:] = [lambda key, value: seen.append((key, value))]
    try:
        out = await call("set", "code_agents.auto_reply", "no", config=config)
        assert (out["new"], out["applied"]) == (False, True)
        assert registry.current("code_agents.auto_reply") is False
        assert seen == [("code_agents.auto_reply", False)]
        assert load_overrides() == {"code_agents": {"auto_reply": False}}
        # Not editable in the schema: still the registry's.
        out = await call("set", "tool_scripts.enabled", "true", config=config)
        assert out["new"] is True and registry.current("tool_scripts.enabled") is True
    finally:
        registry.listeners.clear()
