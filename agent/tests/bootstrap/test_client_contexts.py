"""Client contexts, state attributes and client type in a session (add-client-context-protocol)."""

import asyncio
import json
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from eurus.agent.contexts import ContextRegistry, default_contexts
from eurus.bootstrap import worker

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
NOTES = {"client_notes_append", "client_notes_close"}


def load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def notes_by_key() -> dict:
    """The mobile example with `notes` on its own key instead of a window type."""
    manifest = load("mobile_manifest.json")
    manifest.pop("window_types")
    manifest["contexts"][0]["state"] = "notes_open"
    return manifest


async def session(manifest: dict, attributes: dict | None = None, identity: str = "phone"):
    from eurus.agent.agent import EurusVoiceAgent

    async def perform_rpc(**kw):
        return json.dumps(manifest)

    handlers = {}
    participant = SimpleNamespace(identity=identity, attributes=dict(attributes or {}))
    room = SimpleNamespace(
        local_participant=SimpleNamespace(perform_rpc=AsyncMock(side_effect=perform_rpc)),
        remote_participants={identity: participant},
        on=lambda name, cb: handlers.__setitem__(name, cb),
    )
    agent = EurusVoiceAgent()
    await agent.rebuild()
    await worker._attach_client_tools(room, SimpleNamespace(agent=agent), identity, voice=None)

    async def attributes_changed(changed: dict) -> None:
        participant.attributes.update(changed)
        handlers["participant_attributes_changed"](changed, participant)
        for _ in range(3):
            await asyncio.sleep(0)

    async def disconnect() -> None:
        handlers["participant_disconnected"](participant)
        for _ in range(3):
            await asyncio.sleep(0)

    return agent, attributes_changed, disconnect


def published(agent) -> set[str]:
    return {t.id for t in agent.tools}


@pytest.mark.asyncio
async def test_client_context_follows_its_state_key_and_leaves_with_the_client():
    agent, changed, disconnect = await session(notes_by_key())
    assert "client_notes_open" in published(agent) and not NOTES & published(agent)
    await changed({"eurus.state.notes_open": "1"})
    assert NOTES <= published(agent)
    await changed({"eurus.state.notes_open": "0"})
    await agent.apply_pending()
    assert not NOTES & published(agent)
    await changed({"eurus.state.notes_open": "1"})
    await disconnect()
    assert "notes" not in agent.registry.contexts and not NOTES & published(agent)


@pytest.mark.asyncio
async def test_previous_desktop_manifest_publishes_what_the_internal_table_did():
    agent, _, _ = await session(load("desktop_manifest_legacy.json"), identity="desktop")
    table = ContextRegistry()
    for context in default_contexts():
        table.register(context)
    candidates = set(agent.candidates())
    assert agent.registry.resolve(candidates) == table.resolve(candidates)
    assert agent.client is None and agent.registry.client is None


@pytest.mark.asyncio
async def test_state_attributes_drive_the_known_contexts(caplog):
    agent, changed, _ = await session(
        load("desktop_manifest.json"), {"eurus.state.acp_sessions": "1"}, "desktop"
    )
    assert "code" in agent.registry.active  # read on attach, before any turn
    await changed({"eurus.state.acp_sessions": "0"})
    await agent.apply_pending()
    assert "acp_send" not in published(agent)
    await changed({"eurus.state.windows.pdf": "1"})  # reserved: derived from the snapshot
    assert "pdf" not in agent.registry.active
    before = set(agent.registry.active)
    with caplog.at_level(logging.WARNING):
        await changed({"eurus.state.acp_sessions": "abc"})
        await changed({"eurus.state.acp_sessions": "abc"})
    assert agent.registry.active == before
    assert len([r for r in caplog.records if "invalid state value" in r.message]) == 1


@pytest.mark.asyncio
async def test_state_gone_from_a_client_tool_releases_its_context():
    agent, changed, _ = await session(notes_by_key())
    await changed({"eurus.state.notes_open": "1"})
    registry = agent.registry
    for reply in ('{"ok": false, "code": "busy"}', "could not append"):
        assert not registry.evaluate("client_notes_append", {}, reply, False)
    assert registry.pending == set()
    assert registry.evaluate(
        "client_notes_append", {}, '{"ok": false, "code": "state_gone"}', False
    )
    assert registry.pending == {"notes"}


@pytest.mark.asyncio
async def test_extended_desktop_manifest_owns_the_client_rules():
    agent, _, _ = await session(load("desktop_manifest.json"), identity="desktop")
    registry = agent.registry
    assert agent.client["form"] == "desktop" and registry.client[0] == "desktop"
    assert registry.evaluate("acp_create_session", {}, '{"success": true}', False)
    assert "code" in registry.active
    assert registry.evaluate("client_content_show", {"type": "pdf"}, '{"ok": true}', False)
    assert "pdf" in registry.active
    assert {"acp_send", "client_app_restart"} <= {
        t for c in registry.contexts.values() for t in c.tools
    }


def test_client_type_filters_tools_and_contexts():
    registry = ContextRegistry()
    for context in default_contexts():
        registry.register(context)
    registry.tool_clients["client_x_desktop_only"] = frozenset({("desktop", "*")})
    candidates = {"get_time", "client_x_desktop_only"}
    assert registry.resolve(candidates) == candidates  # no client block: no filter
    registry.client = ("mobile", "ios")
    assert registry.resolve(candidates) == {"get_time"}
    registry.client = ("desktop", "linux")
    assert registry.resolve(candidates) == candidates
    registry.contexts["pdf"].clients = frozenset({("desktop", "macos")})
    registry.activate({"pdf"}, "test")
    assert "pdf_comments" not in registry.resolve({"pdf_comments"})


@pytest.mark.asyncio
async def test_tool_context_event_carries_the_client_type(monkeypatch):
    events = []

    async def emit(name, payload):
        events.append(payload)

    monkeypatch.setattr("eurus.agent.agent.emit", emit)
    agent, changed, _ = await session(notes_by_key())
    await changed({"eurus.state.notes_open": "1"})
    assert events[-1]["added"] == ["notes"]
    assert (events[-1]["form"], events[-1]["os"]) == ("mobile", "ios")
