import asyncio
import json
import sqlite3
from types import SimpleNamespace

import pytest

from eurus.adapters.livekit import memory_rpc
from eurus.adapters.memory_index import MemoryIndex
from eurus.application import context_files as cf


@pytest.fixture
def notes():
    return {"a": [(100.0, "Vendió el auto")], "archive": [(200.0, "El doctor atiende")]}


@pytest.fixture
def rpc(tmp_path, notes):
    methods, tasks = {}, []
    index = MemoryIndex(
        tmp_path / "memory.db",
        lambda: {n: (repr(texts), lambda t=texts: t) for n, texts in notes.items()},
    )
    participant = SimpleNamespace(register_rpc_method=methods.__setitem__)
    runtime = SimpleNamespace(
        agent=SimpleNamespace(
            memory_index=index,
            notes=SimpleNamespace(status=lambda: {"enabled": True, "vault": ""}),
        ),
        _spawn=lambda work: tasks.append(asyncio.ensure_future(work)),
    )
    memory_rpc.register(participant, runtime)

    async def call(name, **payload):
        reply = await methods[name](SimpleNamespace(payload=json.dumps(payload)))
        assert len(reply.encode()) < 15 * 1024  # LiveKit's RPC limit
        return json.loads(reply)

    call.index, call.tasks = index, tasks
    return call


async def built(rpc, **how):
    assert await rpc("memoryBuild", **how) == {"ok": True}
    await asyncio.gather(*rpc.tasks)
    await rpc.index._embedding


@pytest.mark.asyncio
async def test_status_and_build(rpc):
    before = await rpc("memoryStatus")
    assert before["notes"] == {"enabled": True, "vault": ""}
    assert before["ok"] and before["state"] == "none" and not rpc.index.path.exists()
    await built(rpc)
    after = await rpc("memoryStatus")
    assert (after["state"], after["sources"], after["pieces"]) == ("words", 2, 2)
    await built(rpc, rebuild=True)
    assert (await rpc("memoryStatus"))["pieces"] == 2


@pytest.mark.asyncio
async def test_sources_and_what_was_deleted(rpc, notes):
    assert await rpc("memorySources") == {"ok": True, "sources": [], "next": None}
    await built(rpc)
    assert (await rpc("memorySources"))["sources"] == [
        {"name": "archive", "pieces": 1, "vectors": 0, "at": 200.0, "title": ""},
        {"name": "a", "pieces": 1, "vectors": 0, "at": 100.0, "title": ""},
    ]
    del notes["a"]
    await rpc.index.refresh()
    assert [s["name"] for s in (await rpc("memorySources"))["sources"]] == ["archive"]


@pytest.mark.asyncio
async def test_sources_by_pages(rpc, notes):
    notes.update({f"20260101-{i:06}": [(float(i), "algo")] for i in range(150)})
    await built(rpc)
    first = await rpc("memorySources")
    second = await rpc("memorySources", offset=first["next"])
    assert second["next"] is None
    assert len({s["name"] for s in first["sources"] + second["sources"]}) == 152


@pytest.mark.asyncio
async def test_pieces_by_pages_whatever_they_weigh(rpc, notes):
    notes["a"] = [(float(i), f"{i} " + "🍎" * 440) for i in range(30)]
    await built(rpc)
    found, offset = [], 0
    while offset is not None:
        page = await rpc("memoryPieces", source="a", offset=offset)
        found, offset = found + page["pieces"], page["next"]
    assert [p["at"] for p in found] == [float(i) for i in range(30)]
    assert found[0]["vector"] is False


@pytest.mark.asyncio
async def test_search(rpc):
    assert await rpc("memorySearch", query="autos") == {
        "ok": True,
        "hits": [{"source": "a", "title": "", "at": 100.0, "text": "Vendió el auto"}],
        "by_meaning": False,
    }


@pytest.mark.asyncio
async def test_a_database_error_is_told(rpc, monkeypatch):
    def locked():
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(rpc.index, "status", locked)
    assert await rpc("memoryStatus") == {"ok": False, "message": "database is locked"}


@pytest.mark.asyncio
async def test_an_archived_conversation_keeps_its_title(rpc, notes, monkeypatch, tmp_path):
    monkeypatch.setattr(cf, "DIR", tmp_path / "conversations")
    monkeypatch.setattr(cf, "KEEP", 1)
    for cid in ("20260101-100000", "20260102-100000"):
        cf.start(cid)
        cf.set_title(f"título {cid}")
        cf.message("user", "hola")
    assert [c["id"] for c in cf.listing()] == ["20260102-100000"]
    notes["20260101-100000"] = [(300.0, "Una pizza")]
    await built(rpc)
    assert (await rpc("memorySources"))["sources"][0]["title"] == "título 20260101-100000"
    assert (await rpc("memorySearch", query="pizza"))["hits"][0]["title"].startswith("título")
