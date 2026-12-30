"""Ajustes → «Memoria»: the state of the memory index, what it holds, a test search, and building
it (docs/memory.md)."""

from __future__ import annotations

import asyncio
import json
import sqlite3

from eurus.application import context_files

SOURCES_PAGE = 100
PIECES_PAGE = 20
PAGE_BYTES = 14 * 1024  # an RPC reply takes 15 KiB


def register(participant, runtime) -> None:
    """RPC `memoryStatus`, `memorySources`, `memoryPieces`, `memorySearch`, `memoryBuild`."""

    async def status(asked: dict) -> dict:
        agent = runtime.agent
        index = await asyncio.to_thread(agent.memory_index.status)
        return {**index, "notes": await asyncio.to_thread(agent.notes.status)}

    async def sources(asked: dict) -> dict:
        offset = _offset(asked)
        rows = await asyncio.to_thread(
            runtime.agent.memory_index.sources_page, offset, SOURCES_PAGE + 1
        )
        keys = ("name", "pieces", "vectors", "at")
        found = [dict(zip(keys, row, strict=True), title=_title(row[0])) for row in rows]
        return _page("sources", found, offset, SOURCES_PAGE)

    async def pieces(asked: dict) -> dict:
        offset = _offset(asked)
        rows = await asyncio.to_thread(
            runtime.agent.memory_index.pieces_page,
            str(asked.get("source") or ""),
            offset,
            PIECES_PAGE + 1,
        )
        found = [{"at": at, "text": text, "vector": bool(vector)} for at, text, vector in rows]
        return _page("pieces", found, offset, PIECES_PAGE)

    async def search(asked: dict) -> dict:
        hits, by_meaning = await runtime.agent.memory_index.search(str(asked.get("query") or ""))
        found = [
            {"source": hit.source, "title": _title(hit.source), "at": hit.at, "text": hit.text}
            for hit in hits
        ]
        return {"hits": found, "by_meaning": by_meaning}

    async def build(asked: dict) -> dict:
        """Answers at once: the progress is in `memoryStatus`."""
        runtime._spawn(runtime.agent.memory_index.build(rebuild=asked.get("rebuild") is True))
        return {}

    participant.register_rpc_method("memoryStatus", _reply(status))
    participant.register_rpc_method("memorySources", _reply(sources))
    participant.register_rpc_method("memoryPieces", _reply(pieces))
    participant.register_rpc_method("memorySearch", _reply(search))
    participant.register_rpc_method("memoryBuild", _reply(build))


def _reply(answer):
    async def method(data) -> str:
        try:
            reply = {"ok": True, **await answer(json.loads(data.payload or "{}"))}
        except (sqlite3.Error, OSError) as exc:
            reply = {"ok": False, "message": str(exc)}
        return _json(reply)

    return method


def _title(source: str) -> str:
    """Also of the conversations already out of the history, which `conversationList` lacks."""
    return context_files.title(source) if source in context_files.saved() else ""


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def _offset(asked: dict) -> int:
    return max(0, int(asked.get("offset") or 0))


def _page(name: str, rows: list[dict], offset: int, limit: int) -> dict:
    """The rows that fit in one reply, and `next`: the `offset` to ask for, null at the end."""
    size, fit = 0, 0
    for row in rows[:limit]:
        size += len(_json(row).encode()) + 2
        if size > PAGE_BYTES and fit:
            break
        fit += 1
    return {name: rows[:fit], "next": offset + fit if fit < len(rows) else None}
