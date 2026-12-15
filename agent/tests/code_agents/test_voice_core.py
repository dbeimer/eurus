"""AcpVoice as a client of the core: notices, permissions and the `code` context."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from eurus.adapters.livekit.acp_rpc import AcpVoice
from eurus.application import proactive
from tests.adapters.livekit.test_acp_rpc import make_room, make_runtime, settle


class Core:
    def __init__(self, sessions=()):
        self.voice, self.listeners, self.on_connect, self.calls = False, [], [], []
        self.sessions = list(sessions)

    def keep_alive(self):
        pass

    async def call(self, op, timeout=30, **args):
        self.calls.append((op, args))
        if op == "list":
            return {"sessions": self.sessions}
        if op == "requests":
            return {"requests": []}
        return {"ok": True}

    async def emit(self, msg):
        for listener in self.listeners:
            result = listener(msg)
            if asyncio.iscoroutine(result):
                await result


@pytest.fixture(autouse=True)
def fast_grace(monkeypatch):
    monkeypatch.setattr(proactive, "GRACE", 0)


def voice_with(core, **kw):
    runtime, callbacks = make_runtime(**kw)
    voice = AcpVoice(make_room(), runtime, core=core)
    voice.register(SimpleNamespace(register_rpc_method=Mock()))
    return voice, runtime, callbacks


@pytest.mark.asyncio
async def test_registers_as_voice_and_acknowledges_notices():
    core = Core([{"session": "acp-1", "cwd": "/p"}])
    voice, runtime, _ = voice_with(core)
    assert core.voice and voice._on_core_event in core.listeners
    notice = {"key": "n1", "session": "acp-1", "turnId": "turn-1", "response": "Listo."}
    await core.emit({"ev": "notice", "notice": notice})
    assert ("ack", {"notice": "n1"}) in core.calls
    assert ("acp-1", "turn-1") in voice.notices
    await settle(voice)
    await voice.clear()


@pytest.mark.asyncio
async def test_a_core_permission_is_asked_and_answered_with_respond():
    core = Core([{"session": "acp-1", "cwd": "/p"}])
    voice, runtime, _ = voice_with(core)
    request = {
        "id": "perm-1",
        "session": "acp-1",
        "kind": "permission",
        "task": "tests",
        "toolCall": {"title": "Run npm test", "kind": "execute", "rawInput": {"cmd": "npm test"}},
        "options": [
            {"optionId": "ok", "name": "Permitir", "kind": "allow_once"},
            {"optionId": "no", "name": "No", "kind": "reject_once"},
        ],
    }
    await core.emit({"ev": "request", "request": request})
    await core.emit({"ev": "request", "request": {**request, "kind": "write"}})  # screens only
    for _ in range(20):
        await asyncio.sleep(0)
        if "perm-1" in voice.pending:
            break
    voice.pending["perm-1"].future.set_result("ok")
    for _ in range(20):
        await asyncio.sleep(0)
    assert ("respond", {"request": "perm-1", "option": "ok"}) in core.calls
    await voice.clear()


@pytest.mark.asyncio
async def test_resolved_elsewhere_closes_the_question_without_answering():
    core = Core()
    voice, _, _ = voice_with(core)
    request = {
        "id": "perm-2",
        "session": "acp-1",
        "kind": "permission",
        "toolCall": {"title": "x"},
        "options": [{"optionId": "ok", "kind": "allow_once"}],
    }
    await core.emit({"ev": "request", "request": request})
    for _ in range(20):
        await asyncio.sleep(0)
    await core.emit({"ev": "resolved", "request": "perm-2"})
    for _ in range(20):
        await asyncio.sleep(0)
    assert "perm-2" not in voice.pending
    assert not [c for c in core.calls if c[0] == "respond"]


@pytest.mark.asyncio
async def test_core_sessions_drive_the_code_context(monkeypatch):
    core = Core([{"session": "acp-1", "cwd": "/p", "profileName": "claude", "title": "Fix login"}])
    voice, runtime, _ = voice_with(core)
    await core.emit({"ev": "sessions"})
    await asyncio.sleep(0.4)
    assert "code" in runtime.agent.registry.active
    assert json.loads(json.dumps(voice.labels)) == {"acp-1": "p · claude · «Fix login»"}
