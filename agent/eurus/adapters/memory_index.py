"""Search over what does not fit in the prompt: words (SQLite FTS5) and local embeddings.

`storage/memory.db` is derived: it is rebuilt from its sources (the memory archive and the
saved conversations), so deleting it loses nothing. Each search first brings it up to date
with the files that changed. Vectors are made in the background; until the model is there
(first download) the words answer alone. See docs/memory.md.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import sqlite3
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from eurus.adapters.observability.logging import logger
from eurus.application.capability_index import fuse, tokens

PIECE = 450  # characters per piece: what the embedder reads of a text (128 tokens)
BATCH = 32  # pieces embedded before the vectors are saved
WAIT = 2.0  # seconds a search waits for the vectors; the rest is done for the next one
CANDIDATES = 50  # of each ranking, before fusing them
SCHEMA = 1

Text = tuple[float, str]  # (when, what)
Sources = Mapping[str, tuple[str, Callable[[], Iterable[Text]]]]  # name → (stamp, its texts)


@dataclass(frozen=True)
class Hit:
    source: str
    at: float
    text: str


def pieces(text: str, size: int = PIECE) -> list[str]:
    """`text` in parts of at most `size` characters, cut between sentences or lines."""
    out, piece = [], ""
    for part in re.findall(r".+?(?:[.!?…]\s+|\n+|$)", text, re.S):
        if piece and len(piece) + len(part.rstrip()) > size:
            out.append(piece.strip())
            piece = ""
        while len(part.rstrip()) > size:
            out.append(part[:size].strip())
            part = part[size:]
        piece += part
    return [p for p in [*out, piece.strip()] if p]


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
        self._lock = threading.Lock()  # one thread at a time writes

    async def search(
        self, query: str, since: float | None = None, until: float | None = None, k: int = 6
    ) -> tuple[list[Hit], bool]:
        """The `k` best pieces between two times, and whether the search was also by meaning."""
        await asyncio.to_thread(self._sync)
        if self._embedding is None or self._embedding.done():
            self._embedding = asyncio.create_task(self._embed())
        await asyncio.wait({self._embedding}, timeout=WAIT)
        return await asyncio.to_thread(self._rank, query, since, until, k)

    async def between(self, since: float | None, until: float | None) -> list[tuple[str, float]]:
        """The sources with something said between two times, and when last; newest first."""

        def read() -> list[tuple[str, float]]:
            self._sync()
            with self._db() as db:
                return db.execute(
                    "SELECT source, MAX(at) FROM pieces WHERE at >= ? AND at < ?"
                    " GROUP BY source ORDER BY MAX(at) DESC",
                    _range(since, until),
                ).fetchall()

        return await asyncio.to_thread(read)

    async def refresh(self) -> None:
        """What was deleted from its files leaves the index too. Nothing to do before the
        first search."""
        if self.path.exists():
            try:
                await asyncio.to_thread(self._sync)
            except (sqlite3.Error, OSError) as exc:  # the next search tries again
                logger.warning("memory index | not refreshed: {}", exc)

    # ── the database ──────────────────────────────────────────────────────────────────

    @contextlib.contextmanager
    def _db(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:  # commits, or rolls back on an error
                yield db
        finally:
            db.close()

    def _sync(self) -> None:
        with self._lock:
            try:
                self._update()
            except sqlite3.DatabaseError as exc:
                if isinstance(exc, sqlite3.OperationalError):  # busy, disk full: not the file
                    raise
                logger.warning("memory index | unreadable, built again: {}", exc)
                self.path.unlink(missing_ok=True)
                self._update()

    def _update(self) -> None:
        with self._db() as db:
            if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA:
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
                    PRAGMA user_version = {SCHEMA};
                    """
                )
            if db.execute("SELECT name FROM model").fetchone() != (self._model,):
                db.execute("UPDATE pieces SET vector = NULL")  # of another model
                db.execute("DELETE FROM model")
                db.execute("INSERT INTO model VALUES (?)", (self._model,))
            known = dict(db.execute("SELECT name, stamp FROM sources"))
            sources = self._sources()
            for name in known.keys() - sources.keys():
                self._put(db, name, [])
                db.execute("DELETE FROM sources WHERE name = ?", (name,))
            for name, (stamp, read) in sources.items():
                if known.get(name) != stamp:
                    self._put(db, name, [(at, p) for at, text in read() for p in pieces(text)])
                    db.execute("INSERT OR REPLACE INTO sources VALUES (?, ?)", (name, stamp))

    @staticmethod
    def _put(db, source: str, texts: list[Text]) -> None:
        """The pieces of `source` become `texts`; those already there keep their vector."""
        rows = db.execute("SELECT at, text, id FROM pieces WHERE source = ?", (source,))
        old = {(at, text): row for at, text, row in rows}
        gone = [(row,) for key, row in old.items() if key not in set(texts)]
        db.executemany("DELETE FROM pieces WHERE id = ?", gone)
        db.executemany("DELETE FROM words WHERE rowid = ?", gone)
        for at, text in dict.fromkeys(texts):
            if (at, text) not in old:
                row = db.execute(
                    "INSERT INTO pieces (source, at, text) VALUES (?, ?, ?)", (source, at, text)
                ).lastrowid
                stems = " ".join(tokens(text))
                db.execute("INSERT INTO words (rowid, stems) VALUES (?, ?)", (row, stems))

    # ── vectors ───────────────────────────────────────────────────────────────────────

    async def _embed(self) -> None:
        if self._embedder is None:
            if self._embedder_factory is None:
                return
            try:
                self._embedder = await asyncio.to_thread(self._embedder_factory)
            except Exception as exc:  # noqa: BLE001 - no model: the words answer alone
                logger.warning("memory index | model unavailable, searching by words: {}", exc)
                self._embedder_factory = None
                return
        try:
            while await asyncio.to_thread(self._embed_batch):
                pass
        except Exception as exc:  # noqa: BLE001 - the next search goes on from here
            logger.warning("memory index | vectors not saved: {}", exc)

    def _embed_batch(self) -> int:
        with self._db() as db:
            rows = db.execute(
                "SELECT id, text FROM pieces WHERE vector IS NULL ORDER BY at DESC LIMIT ?",
                (BATCH,),
            ).fetchall()
        if not rows:
            return 0
        vectors = self._embedder.embed([text for _, text in rows])
        with self._lock, self._db() as db:
            db.executemany(
                "UPDATE pieces SET vector = ? WHERE id = ? AND text = ?",
                [
                    (np.asarray(v, dtype=np.float16).tobytes(), row, text)
                    for v, (row, text) in zip(vectors, rows, strict=True)
                ],
            )
        return len(rows)

    # ── ranking ───────────────────────────────────────────────────────────────────────

    def _rank(
        self, query: str, since: float | None, until: float | None, k: int
    ) -> tuple[list[Hit], bool]:
        span, rankings, meaning = _range(since, until), [], False
        with self._db() as db:
            if terms := " OR ".join(f'"{t}"' for t in dict.fromkeys(tokens(query))):
                rankings.append(
                    db.execute(
                        "SELECT p.id, -bm25(words) FROM words JOIN pieces p ON p.id = words.rowid"
                        " WHERE words MATCH ? AND p.at >= ? AND p.at < ?"
                        " ORDER BY bm25(words) LIMIT ?",
                        (terms, *span, CANDIDATES),
                    ).fetchall()
                )
            if self._embedder is not None:
                # ponytail: every vector is read on each search; keep the matrix in memory if
                # the history ever reaches hundreds of thousands of pieces.
                rows = db.execute(
                    "SELECT id, vector FROM pieces WHERE vector IS NOT NULL AND at >= ? AND at < ?",
                    span,
                ).fetchall()
                if rows:
                    matrix = np.frombuffer(b"".join(v for _, v in rows), dtype=np.float16)
                    matrix = matrix.reshape(len(rows), -1).astype(np.float32)
                    scores = matrix @ np.asarray(self._embedder.embed([query])[0], np.float32)
                    best = np.argsort(-scores)[:CANDIDATES]
                    rankings.append([(rows[i][0], float(scores[i])) for i in best])
                    meaning = True
            hits = []
            for row, _ in fuse(rankings)[:k]:
                found = db.execute("SELECT source, at, text FROM pieces WHERE id = ?", (row,))
                hits += [Hit(*r) for r in found]
        return hits, meaning


def _range(since: float | None, until: float | None) -> tuple[float, float]:
    return (0.0 if since is None else since, 1e12 if until is None else until)
