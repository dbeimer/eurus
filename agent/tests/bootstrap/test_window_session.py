"""Window snapshots in a session (add-window-layer 3.2, 4.4)."""

import json
from pathlib import Path

import pytest

from tests.bootstrap.test_client_contexts import published, session

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
PDF = {
    "id": "content-1",
    "type": "pdf",
    "title": "a.pdf",
    "actions": ["close", "focus"],
    "pinned": False,
    "maximized": False,
}


def snapshot(rev, *windows, active=None, epoch="e1"):
    return json.dumps(
        {"v": 1, "epoch": epoch, "rev": rev, "active": active, "windows": list(windows)}
    )


def desktop() -> dict:
    manifest = json.loads((FIXTURES / "desktop_manifest_legacy.json").read_text())
    manifest["window_types"] = [
        {"type": "content", "label": "contenido"},
        {"type": "pdf", "label": "PDF", "context": "pdf"},
        {"type": "acp", "label": "panel de agente de código"},
    ]
    return manifest


@pytest.mark.asyncio
async def test_pdf_follows_the_window_snapshot_and_the_client():
    attributes = {"eurus.state.windows": snapshot(1, PDF, active="content-1")}
    agent, changed, disconnect = await session(desktop(), attributes, "desktop")
    assert "pdf" in agent.registry.active  # before the first turn
    assert "pdf_comments" in published(agent)
    await changed({"eurus.state.windows": snapshot(2)})
    await agent.apply_pending()  # the next user turn
    assert "pdf_comments" not in published(agent)
    await changed({"eurus.state.windows": snapshot(3, PDF)})
    assert "pdf" in agent.registry.active
    await disconnect()
    await agent.apply_pending()
    assert "pdf" not in agent.registry.active
    assert agent.windows.windows("desktop") == ()


@pytest.mark.asyncio
async def test_windows_event_reports_every_window_closed_on_disconnect(monkeypatch):
    events = []

    async def emit(name, payload):
        events.append((name, payload))

    monkeypatch.setattr("eurus.application.events.emit", emit)  # imported at attach time

    attributes = {"eurus.state.windows": snapshot(1, PDF, active="content-1")}
    agent, _, disconnect = await session(desktop(), attributes, "desktop")
    await disconnect()
    closed = [p for n, p in events if n == "WINDOWS" and p["closed"]]
    assert closed and closed[-1]["closed"] == ["content-1"]


@pytest.mark.asyncio
async def test_mobile_example_follows_its_note_windows():
    manifest = json.loads((FIXTURES / "mobile_manifest.json").read_text())
    agent, changed, _ = await session(manifest)
    window_tools = {n for n in published(agent) if n.startswith("client_window_")}
    assert window_tools == {"client_window_list", "client_window_close", "client_window_focus"}
    await changed({"eurus.state.windows": (FIXTURES / "mobile_windows.json").read_text()})
    assert "notes" in agent.registry.active and "client_notes_append" in published(agent)
    await changed({"eurus.state.windows": snapshot(99, epoch="1794592464557")})
    await agent.apply_pending()
    assert "client_notes_append" not in published(agent)
