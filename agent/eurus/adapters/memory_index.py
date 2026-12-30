from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import sqlite3
import threading
import time
from collections import deque
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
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
CENTRE_FROM = 50  # with fewer pieces their mean says little
SCHEMA_VERSION = 3
LOG_LINES, LOG_CHARS = 30, 300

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
        self.progress: tuple[int, int] | None = None  # sources read, of how many; None: no sync
        self.log: deque[tuple[str, str, str]] = deque(maxlen=LOG_LINES)  # (time, level, text)

    def _note(self, level: str, text: str) -> None:
        logger.log(level, "memory index | {}", text)
        now = datetime.now().isoformat(timespec="seconds")
        self.log.append((now, level.lower(), text[:LOG_CHARS]))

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
        return self._start_embedding()

    async def unsaid(
        self, query: str, since: float | None = None, until: float | None = None
    ) -> list[str]:
        """The words of the query that no text of the period has, in any of their endings."""
        scope = _Scope(since, until)

        def absent() -> list[str]:
            with self._db() as db:
                return [
                    word
                    for word in dict.fromkeys(re.findall(r"\w+", query))
                    if tokens(word) and not self._by_words(db, word, scope)
                ]

        return await asyncio.to_thread(absent)

    def _start_embedding(self) -> asyncio.Task:
        if self._embedding is None or self._embedding.done():
            self._embedding = asyncio.create_task(self._embed_missing())
        return self._embedding

    async def pending(self) -> int:
        def without_vector() -> int:
            with self._db() as db:
                return db.execute("SELECT COUNT(*) FROM pieces WHERE vector IS NULL").fetchone()[0]

        return await asyncio.to_thread(without_vector)

    async def build(self, rebuild: bool = False) -> None:
        """Creates the index without waiting for a search, or makes it again from nothing."""
        try:
            await asyncio.to_thread(self._sync, rebuild)
        except (sqlite3.Error, OSError) as exc:
            self._note("WARNING", f"No se pudo crear el índice: {exc}")
            return
        if self._embedding is not None:  # one that was ending may not have seen the new pieces
            await asyncio.wait({self._embedding})
        self._start_embedding()

    def status(self) -> dict:
        """What the index has and is doing. Never creates it."""
        with self._saved() as db:
            sources, pieces, vectors = (
                db.execute(
                    "SELECT COUNT(DISTINCT source), COUNT(*), COUNT(vector) FROM pieces"
                ).fetchone()
                if db
                else (0, 0, 0)
            )
            created = db is not None
        progress = self.progress
        no_model = self._embedder is None and self._embedder_factory is None
        if progress or (self._embedding is not None and not self._embedding.done()):
            state = "indexing"
        elif not created:
            state = "none"
        elif no_model or (pieces and not vectors):
            state = "words"
        else:
            state = "ready"
        read, total = progress or (0, 0)
        return {
            "state": state,
            "read": read,
            "total": total,
            "sources": sources,
            "pieces": pieces,
            "vectors": vectors,
            "model": self._model,
            "log": list(self.log),
        }

    def sources_page(self, offset: int, limit: int) -> list[tuple[str, int, int, float]]:
        """(source, pieces, vectors, last date), newest first."""
        return self._saved_rows(
            "SELECT source, COUNT(*), COUNT(vector), MAX(at) FROM pieces"
            " GROUP BY source ORDER BY MAX(at) DESC, source LIMIT ? OFFSET ?",
            (limit, offset),
        )

    def pieces_page(self, source: str, offset: int, limit: int) -> list[tuple[float, str, int]]:
        """(date, text, whether it has a vector), in the order they were said."""
        return self._saved_rows(
            "SELECT at, text, vector IS NOT NULL FROM pieces WHERE source = ?"
            " ORDER BY at, id LIMIT ? OFFSET ?",
            (source, limit, offset),
        )

    def _saved_rows(self, sql: str, args: tuple) -> list[tuple]:
        with self._saved() as db:
            return db.execute(sql, args).fetchall() if db else []

    @contextlib.contextmanager
    def _saved(self):
        """The index as it is on disk, in one snapshot; None if there is none to read."""
        if not self.path.exists():
            yield None
            return
        uri = f"{self.path.absolute().as_uri()}?mode=rw"  # unlike the default, never creates it
        with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=10)) as db:
            try:
                db.execute("BEGIN")
                usable = db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
            except sqlite3.OperationalError:
                raise
            except sqlite3.DatabaseError:  # unreadable: the next sync makes it again
                usable = False
            yield db if usable else None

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
                self._note("WARNING", f"No se pudo poner al día: {exc}")
                return
            self._start_embedding()  # so that the next search already has them

    @contextlib.contextmanager
    def _db(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute("PRAGMA secure_delete = ON")
            yield db

    def _sync(self, rebuild: bool = False) -> None:
        with self._writing:
            self.progress = (0, 0)
            try:
                self._update(rebuild)
            except sqlite3.OperationalError:
                raise
            except sqlite3.DatabaseError as exc:
                self._note("WARNING", f"Índice ilegible, se rehace: {exc}")
                self.path.unlink(missing_ok=True)
                self._update()
            finally:
                self.progress = None

    def _update(self, rebuild: bool = False) -> None:
        started = time.monotonic()
        with self._db() as db:
            if rebuild or db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                self._create(db)
            if db.execute("SELECT name FROM model").fetchone() != (self._model,):
                self._forget_vectors(db)
            known = dict(db.execute("SELECT name, stamp FROM sources"))
            sources = self._sources()
            removed = known.keys() - sources.keys()
            changed = [(n, *source) for n, source in sources.items() if known.get(n) != source[0]]
            if not removed and not changed:
                return
            self.progress = (0, len(changed))
            added = gone = 0
            # Each source is committed on its own: `status` sees it, and is not kept waiting.
            for name in removed:
                gone += self._replace_pieces(db, name, [])[1]
                db.execute("DELETE FROM sources WHERE name = ?", (name,))
                db.commit()
            for done, (name, stamp, read) in enumerate(changed, 1):
                new, old = self._replace_pieces(
                    db, name, [(at, p) for at, text in read() for p in pieces(text)]
                )
                db.execute("INSERT OR REPLACE INTO sources VALUES (?, ?)", (name, stamp))
                db.commit()
                added, gone = added + new, gone + old
                self.progress = (done, len(changed))
        if added or gone:  # the live conversation changes at every search, mostly for nothing
            seconds = time.monotonic() - started
            self._note(
                "INFO",
                f"{len(changed)} fuentes leídas y {len(removed)} borradas en {seconds:.1f} s:"
                f" {added} fragmentos nuevos, {gone} quitados",
            )

    @staticmethod
    def _create(db) -> None:
        db.executescript(
            f"""
            PRAGMA user_version = 0;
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
            CREATE INDEX pieces_text ON pieces (text);
            CREATE INDEX pieces_pending ON pieces (at) WHERE vector IS NULL;
            CREATE VIRTUAL TABLE words USING fts5 (stems);
            INSERT INTO words (words, rank) VALUES ('secure-delete', 1);
            CREATE TABLE model (name TEXT);
            VACUUM;
            PRAGMA user_version = {SCHEMA_VERSION};
            """
        )

    def _forget_vectors(self, db) -> None:
        db.execute("UPDATE pieces SET vector = NULL")
        db.execute("DELETE FROM model")
        db.execute("INSERT INTO model VALUES (?)", (self._model,))

    @staticmethod
    def _replace_pieces(db, source: str, texts: list[DatedText]) -> tuple[int, int]:
        rows = db.execute("SELECT at, text, id FROM pieces WHERE source = ?", (source,))
        kept = {(at, text): row for at, text, row in rows}
        wanted = dict.fromkeys(texts)
        gone = [(row,) for key, row in kept.items() if key not in wanted]
        db.executemany("DELETE FROM pieces WHERE id = ?", gone)
        db.executemany("DELETE FROM words WHERE rowid = ?", gone)
        new = [key for key in wanted if key not in kept]
        for at, text in new:
            row = db.execute(
                "INSERT INTO pieces (source, at, text) VALUES (?, ?, ?)", (source, at, text)
            ).lastrowid
            stems = " ".join(tokens(text))
            db.execute("INSERT INTO words (rowid, stems) VALUES (?, ?)", (row, stems))
        return len(new), len(gone)

    async def _embed_missing(self) -> None:
        try:
            if self._embedder is None and self._embedder_factory is not None:
                self._note("INFO", "Cargando el modelo (la primera vez se descarga)")
                self._embedder = await asyncio.to_thread(self._embedder_factory)
        except Exception as exc:
            self._note("WARNING", f"El modelo no carga, se busca solo por palabras: {exc}")
            self._embedder_factory = None
        if self._embedder is None:
            return
        done, started = 0, time.monotonic()
        batch_started = started
        try:
            while batch := await asyncio.to_thread(self._embed_batch):
                done += batch
                await asyncio.sleep(self._rest_per_batch * (time.monotonic() - batch_started))
                batch_started = time.monotonic()
        except Exception as exc:
            self._note("WARNING", f"No se pudieron guardar los vectores: {exc}")
        if done:
            self._note("INFO", f"{done} vectores creados en {time.monotonic() - started:.1f} s")

    def _embed_batch(self) -> int:
        """The vectors of the newest texts without one. A text said in several sources (a resumed
        conversation repeats its messages) is embedded once."""
        with self._db() as db:
            texts = [
                text
                for (text,) in db.execute(
                    "SELECT DISTINCT text FROM (SELECT text FROM pieces WHERE vector IS NULL"
                    " ORDER BY at DESC LIMIT ?)",
                    (EMBED_BATCH,),
                )
            ]
            same = db.execute(
                "SELECT id, text, vector FROM pieces"
                f" WHERE text IN ({', '.join('?' * len(texts))})",
                texts,
            ).fetchall()
        if not texts:
            return 0
        vectors = {text: vector for _, text, vector in same if vector is not None}
        new = [text for text in texts if text not in vectors]
        if new:
            for text, vector in zip(new, self._embedder.embed(new), strict=True):
                vectors[text] = np.asarray(vector, dtype=np.float16).tobytes()
        missing = [(vectors[text], row, text) for row, text, vector in same if vector is None]
        with self._writing, self._db() as db:
            db.executemany("UPDATE pieces SET vector = ? WHERE id = ? AND text = ?", missing)
        return len(missing)

    def _rank(self, query: str, scope: _Scope, k: int) -> tuple[list[Hit], bool]:
        with self._db() as db:
            db.execute("BEGIN")  # one snapshot: a sync meanwhile may delete what was found
            by_words = self._by_words(db, query, scope)
            by_meaning = self._by_meaning(db, query, scope)
            scores = dict(fuse([by_words, by_meaning]))
            # A piece still without its vector is in one list only, and any piece in both would
            # go before it: its place by words counts for the two.
            for row, _ in by_words:
                if db.execute("SELECT vector IS NULL FROM pieces WHERE id = ?", (row,)).fetchone()[
                    0
                ]:
                    scores[row] *= 2
            found: dict[str, Hit] = {}  # by text: a repeated one takes a single place
            for row in sorted(scores, key=scores.get, reverse=True):
                if len(found) == k:
                    break
                hit = Hit(
                    *db.execute(
                        "SELECT source, at, text FROM pieces WHERE id = ?", (row,)
                    ).fetchone()
                )
                found.setdefault(hit.text, hit)
        return list(found.values()), bool(by_meaning)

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
        vector, stacked = _centred(np.asarray(vector), stacked.reshape(len(ids), -1))
        scores = np.asarray(self._embedder.dot(vector, stacked))
        return [(ids[i], float(scores[i])) for i in np.argsort(-scores)[:RANKING_DEPTH]]


def _centred(query: np.ndarray, vectors: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Both without what every piece has in common: with this model any two texts score about
    0.8, and a few pieces come close to every question (docs/memory.md, «Evaluación»)."""
    if len(vectors) < CENTRE_FROM:
        return query, vectors
    mean = vectors.mean(axis=0)
    query, vectors = query - mean, vectors - mean
    lengths = np.linalg.norm(vectors, axis=1, keepdims=True)
    return query / (np.linalg.norm(query) or 1.0), vectors / np.where(lengths > 0, lengths, 1.0)
