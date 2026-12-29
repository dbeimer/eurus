from __future__ import annotations

import asyncio
import contextlib
import sqlite3
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from eurus.adapters.observability.logging import logger
from eurus.application.capability_index import fuse, tokens
from eurus.tools.reading_tool import sentences

PIECE_CHARS = 450
EMBED_BATCH = 32
VECTORS_WAIT_SECONDS = 2.0
RANKING_DEPTH = 50
SCHEMA_VERSION = 1

DatedText = tuple[float, str]
Stamp = str
Sources = Mapping[str, tuple[Stamp, Callable[[], Iterable[DatedText]]]]


@dataclass(frozen=True)
class Hit:
    source: str
    at: float
    text: str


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
    ) -> None:
        self.path, self._sources, self._model = path, sources, model
        self._embedder_factory = embedder_factory
        self._embedder = None
        self._embedding: asyncio.Task | None = None
        self._writing = threading.Lock()

    async def search(
        self, query: str, since: float | None = None, until: float | None = None, k: int = 6
    ) -> tuple[list[Hit], bool]:
        await asyncio.to_thread(self._sync)
        if self._embedding is None or self._embedding.done():
            self._embedding = asyncio.create_task(self._embed_missing())
        await asyncio.wait({self._embedding}, timeout=VECTORS_WAIT_SECONDS)
        return await asyncio.to_thread(self._rank, query, _span(since, until), k)

    async def sources_between(
        self, since: float | None, until: float | None
    ) -> list[tuple[str, float]]:
        def newest_first() -> list[tuple[str, float]]:
            self._sync()
            with self._db() as db:
                return db.execute(
                    "SELECT source, MAX(at) FROM pieces WHERE at >= ? AND at < ?"
                    " GROUP BY source ORDER BY MAX(at) DESC",
                    _span(since, until),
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
            while await asyncio.to_thread(self._embed_batch):
                pass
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

    def _rank(self, query: str, span: tuple[float, float], k: int) -> tuple[list[Hit], bool]:
        with self._db() as db:
            by_words = self._by_words(db, query, span)
            by_meaning = self._by_meaning(db, query, span)
            found = [
                db.execute("SELECT source, at, text FROM pieces WHERE id = ?", (row,)).fetchone()
                for row, _ in fuse([by_words, by_meaning])[:k]
            ]
        return [Hit(*hit) for hit in found if hit], bool(by_meaning)

    @staticmethod
    def _by_words(db, query: str, span: tuple[float, float]) -> list[tuple[int, float]]:
        terms = " OR ".join(f'"{term}"' for term in dict.fromkeys(tokens(query)))
        if not terms:
            return []
        return db.execute(
            "SELECT p.id, -bm25(words) FROM words JOIN pieces p ON p.id = words.rowid"
            " WHERE words MATCH ? AND p.at >= ? AND p.at < ? ORDER BY bm25(words) LIMIT ?",
            (terms, *span, RANKING_DEPTH),
        ).fetchall()

    def _by_meaning(self, db, query: str, span: tuple[float, float]) -> list[tuple[int, float]]:
        if self._embedder is None:
            return []
        rows = db.execute(
            "SELECT id, vector FROM pieces WHERE vector IS NOT NULL AND at >= ? AND at < ?", span
        ).fetchall()
        if not rows:
            return []
        ids, blobs = zip(*rows, strict=True)
        stacked = np.frombuffer(b"".join(blobs), dtype=np.float16).astype(np.float32)
        (vector,) = self._embedder.embed([query])
        scores = np.asarray(self._embedder.dot(vector, stacked.reshape(len(ids), -1)))
        return [(ids[i], float(scores[i])) for i in np.argsort(-scores)[:RANKING_DEPTH]]


def _span(since: float | None, until: float | None) -> tuple[float, float]:
    return (float("-inf") if since is None else since, float("inf") if until is None else until)
