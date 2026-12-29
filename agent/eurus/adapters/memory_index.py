from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from eurus.adapters.observability.logging import logger
from eurus.application.capability_index import fuse, tokens
from eurus.tools.reading_tool import sentences

PIECE_CHARS = 450
EMBED_BATCH = 32
VECTORS_WAIT_SECONDS = 2.0
WORTH_WAITING_PIECES = 8 * EMBED_BATCH
RANKING_DEPTH = 50
SCHEMA_VERSION = 1

DatedText = tuple[float, str]
Stamp = str
Sources = Mapping[str, tuple[Stamp, Callable[[], Iterable[DatedText]]]]


def stamp_of(stat: os.stat_result) -> Stamp:
    return f"{stat.st_mtime_ns} {stat.st_size}"


@dataclass(frozen=True)
class Hit:
    source: str
    at: float
    text: str


class _Scope:
    def __init__(
        self, since: float | None, until: float | None, only: Collection[str] | None = None
    ) -> None:
        self.where = "at >= ? AND at < ?"
        self.values: tuple[float | str, ...] = (
            float("-inf") if since is None else since,
            float("inf") if until is None else until,
        )
        if only is not None:
            self.where += " AND source IN (SELECT value FROM json_each(?))"
            self.values += (json.dumps(list(only)),)


def pieces(text: str, size: int = PIECE_CHARS) -> list[str]:
    out = [""]
    for _, sentence in sentences(text, limit=size):
        if len(out[-1]) + len(sentence.rstrip()) > size:
            out.append("")
        out[-1] += sentence
    return [piece for piece in map(str.strip, out) if piece]


class MemoryIndex:
    def __init__(
        self,
        path: Path,
        sources: Callable[[], Sources],
        embedder_factory: Callable[[], object] | None = None,
        model: str = "",
        rest_per_batch: float = 0.0,
    ) -> None:
        self.path, self._sources, self._model = path, sources, model
        self._rest_per_batch = rest_per_batch
        self._embedder_factory = embedder_factory
        self._embedder = None
        self._embedding: asyncio.Task | None = None
        self._writing = threading.Lock()

    async def search(
        self, query: str, since: float | None = None, until: float | None = None, k: int = 6
    ) -> tuple[list[Hit], bool]:
        embedding = await self.prepare()
        if await self.pending() <= WORTH_WAITING_PIECES:
            await asyncio.wait({embedding}, timeout=VECTORS_WAIT_SECONDS)
        return await self.search_indexed(query, since, until, k)

    async def search_indexed(
        self,
        query: str,
        since: float | None = None,
        until: float | None = None,
        k: int = 6,
        only: Collection[str] | None = None,
    ) -> tuple[list[Hit], bool]:
        return await asyncio.to_thread(self._rank, query, _Scope(since, until, only), k)

    async def prepare(self) -> asyncio.Task:
        await asyncio.to_thread(self._sync)
        if self._embedding is None or self._embedding.done():
            self._embedding = asyncio.create_task(self._embed_missing())
        return self._embedding

    async def pending(self) -> int:
        def without_vector() -> int:
            with self._db() as db:
                return db.execute("SELECT COUNT(*) FROM pieces WHERE vector IS NULL").fetchone()[0]

        return await asyncio.to_thread(without_vector)

    async def sources_between(
        self, since: float | None, until: float | None
    ) -> list[tuple[str, float]]:
        scope = _Scope(since, until)

        def newest_first() -> list[tuple[str, float]]:
            self._sync()
            with self._db() as db:
                return db.execute(
                    f"SELECT source, MAX(at) FROM pieces WHERE {scope.where}"
                    " GROUP BY source ORDER BY MAX(at) DESC",
                    scope.values,
                ).fetchall()

        return await asyncio.to_thread(newest_first)

    async def refresh(self) -> None:
        if self.path.exists():
            try:
                await asyncio.to_thread(self._sync)
            except (sqlite3.Error, OSError) as exc:
                logger.warning("memory index | not refreshed: {}", exc)

    @contextlib.contextmanager
    def _db(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            yield db

    def _sync(self) -> None:
        with self._writing:
            try:
                self._update()
            except sqlite3.OperationalError:
                raise
            except sqlite3.DatabaseError as exc:
                logger.warning("memory index | unreadable, built again: {}", exc)
                self.path.unlink(missing_ok=True)
                self._update()

    def _update(self) -> None:
        with self._db() as db:
            if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                self._create(db)
            if db.execute("SELECT name FROM model").fetchone() != (self._model,):
                self._forget_vectors(db)
            known = dict(db.execute("SELECT name, stamp FROM sources"))
            sources = self._sources()
            for name in known.keys() - sources.keys():
                self._replace_pieces(db, name, [])
                db.execute("DELETE FROM sources WHERE name = ?", (name,))
            for name, (stamp, read) in sources.items():
                if known.get(name) != stamp:
                    self._replace_pieces(
                        db, name, [(at, p) for at, text in read() for p in pieces(text)]
                    )
                    db.execute("INSERT OR REPLACE INTO sources VALUES (?, ?)", (name, stamp))

    @staticmethod
    def _create(db) -> None:
        db.executescript(
            f"""
            DROP TABLE IF EXISTS sources;
            DROP TABLE IF EXISTS pieces;
            DROP TABLE IF EXISTS words;
            DROP TABLE IF EXISTS model;
            CREATE TABLE sources (name TEXT PRIMARY KEY, stamp TEXT);
            CREATE TABLE pieces (
                id INTEGER PRIMARY KEY, source TEXT, at REAL, text TEXT, vector BLOB
            );
            CREATE INDEX pieces_source ON pieces (source);
            CREATE INDEX pieces_at ON pieces (at);
            CREATE INDEX pieces_pending ON pieces (at) WHERE vector IS NULL;
            CREATE VIRTUAL TABLE words USING fts5 (stems);
            CREATE TABLE model (name TEXT);
            PRAGMA user_version = {SCHEMA_VERSION};
            """
        )

    def _forget_vectors(self, db) -> None:
        db.execute("UPDATE pieces SET vector = NULL")
        db.execute("DELETE FROM model")
        db.execute("INSERT INTO model VALUES (?)", (self._model,))

    @staticmethod
    def _replace_pieces(db, source: str, texts: list[DatedText]) -> None:
        rows = db.execute("SELECT at, text, id FROM pieces WHERE source = ?", (source,))
        kept = {(at, text): row for at, text, row in rows}
        wanted = dict.fromkeys(texts)
        gone = [(row,) for key, row in kept.items() if key not in wanted]
        db.executemany("DELETE FROM pieces WHERE id = ?", gone)
        db.executemany("DELETE FROM words WHERE rowid = ?", gone)
        for at, text in (key for key in wanted if key not in kept):
            row = db.execute(
                "INSERT INTO pieces (source, at, text) VALUES (?, ?, ?)", (source, at, text)
            ).lastrowid
            stems = " ".join(tokens(text))
            db.execute("INSERT INTO words (rowid, stems) VALUES (?, ?)", (row, stems))

    async def _embed_missing(self) -> None:
        try:
            if self._embedder is None and self._embedder_factory is not None:
                self._embedder = await asyncio.to_thread(self._embedder_factory)
        except Exception as exc:
            logger.warning("memory index | model unavailable, searching by words: {}", exc)
            self._embedder_factory = None
        if self._embedder is None:
            return
        try:
            started = time.monotonic()
            while await asyncio.to_thread(self._embed_batch):
                await asyncio.sleep(self._rest_per_batch * (time.monotonic() - started))
                started = time.monotonic()
        except Exception as exc:
            logger.warning("memory index | vectors not saved: {}", exc)

    def _embed_batch(self) -> int:
        with self._db() as db:
            rows = db.execute(
                "SELECT id, text FROM pieces WHERE vector IS NULL ORDER BY at DESC LIMIT ?",
                (EMBED_BATCH,),
            ).fetchall()
        if not rows:
            return 0
        vectors = self._embedder.embed([text for _, text in rows])
        with self._writing, self._db() as db:
            db.executemany(
                "UPDATE pieces SET vector = ? WHERE id = ? AND text = ?",
                [
                    (np.asarray(vector, dtype=np.float16).tobytes(), row, text)
                    for vector, (row, text) in zip(vectors, rows, strict=True)
                ],
            )
        return len(rows)

    def _rank(self, query: str, scope: _Scope, k: int) -> tuple[list[Hit], bool]:
        with self._db() as db:
            by_words = self._by_words(db, query, scope)
            by_meaning = self._by_meaning(db, query, scope)
            found = [
                db.execute("SELECT source, at, text FROM pieces WHERE id = ?", (row,)).fetchone()
                for row, _ in fuse([by_words, by_meaning])[:k]
            ]
        return [Hit(*hit) for hit in found if hit], bool(by_meaning)

    @staticmethod
    def _by_words(db, query: str, scope: _Scope) -> list[tuple[int, float]]:
        terms = " OR ".join(f'"{term}"' for term in dict.fromkeys(tokens(query)))
        if not terms:
            return []
        return db.execute(
            "SELECT p.id, -bm25(words) FROM words JOIN pieces p ON p.id = words.rowid"
            f" WHERE words MATCH ? AND {scope.where} ORDER BY bm25(words) LIMIT ?",
            (terms, *scope.values, RANKING_DEPTH),
        ).fetchall()

    def _by_meaning(self, db, query: str, scope: _Scope) -> list[tuple[int, float]]:
        if self._embedder is None:
            return []
        rows = db.execute(
            f"SELECT id, vector FROM pieces WHERE vector IS NOT NULL AND {scope.where}",
            scope.values,
        ).fetchall()
        if not rows:
            return []
        ids, blobs = zip(*rows, strict=True)
        stacked = np.frombuffer(b"".join(blobs), dtype=np.float16).astype(np.float32)
        (vector,) = self._embedder.embed([query])
        scores = np.asarray(self._embedder.dot(vector, stacked.reshape(len(ids), -1)))
        return [(ids[i], float(scores[i])) for i in np.argsort(-scores)[:RANKING_DEPTH]]
