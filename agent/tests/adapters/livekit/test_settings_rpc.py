import json
from types import SimpleNamespace

import pytest

from eurus.adapters.livekit import settings_rpc
from eurus.application import settings_registry as registry
from eurus.tools.settings_tool import settings


class Participant:
    def __init__(self):
        self.rpc, self.attrs = {}, []

    def register_rpc_method(self, name, handler):
        self.rpc[name] = handler

    async def set_attributes(self, attrs):
        self.attrs.append(attrs)


@pytest.fixture
def room():
    registry.bind("tool_scripts.enabled", False)
    registry.bind("code_agents.auto_reply", True)
    registry.bind("reading.auto_resume", True)
    pending = []
    p = Participant()
    settings_rpc.register(p, pending.append)
    return p, pending


async def call(p, name, **payload):
    return json.loads(await p.rpc[name](SimpleNamespace(payload=json.dumps(payload))))


@pytest.mark.asyncio
async def test_list_set_and_change_event(room):
    p, pending = room
    rows = (await call(p, "settingsList"))["settings"]
    assert {r["key"] for r in rows} == {
        "tool_scripts.enabled",
        "code_agents.auto_reply",
        "reading.auto_resume",
    }
    assert all("value" in r and "source" in r for r in rows)

    bad = await call(p, "settingsSet", key="tool_scripts.enabled", value="quizás")
    assert bad["code"] == "invalid_value" and not pending

    assert (await call(p, "settingsSet", key="tool_scripts.enabled", value=True))["ok"]
    await settings(None, "set", "tool_scripts.enabled", "false")  # by voice
    for coro in pending:
        await coro
    events = [json.loads(a[settings_rpc.ATTRIBUTE]) for a in p.attrs]
    assert [(e["key"], e["value"]) for e in events] == [
        ("tool_scripts.enabled", True),
        ("tool_scripts.enabled", False),
    ]
    rows = (await call(p, "settingsList"))["settings"]
    row = next(r for r in rows if r["key"] == "tool_scripts.enabled")
    assert (row["value"], row["source"]) == (False, "voz")
