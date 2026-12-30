import contextlib
import sqlite3
import threading

import numpy as np
import pytest

from eurus.adapters import memory_index as mi

CONCEPTS = (("coche", "auto", "vehículo"), ("médico", "doctor", "consulta"), ("pizza", "cena"))


class FakeEmbedder:
    def __init__(self):
        self.texts = []

    def embed(self, texts):
        self.texts += texts
        out = []
        for text in texts:
            v = [float(any(w in text.lower() for w in words)) for words in CONCEPTS]
            norm = sum(x * x for x in v) ** 0.5 or 1.0
            out.append([x / norm for x in v])
        return out

    @staticmethod
    def dot(query, stacked):
        return stacked @ np.asarray(query, dtype=np.float32)


@pytest.fixture
def notes():
    return {"a": [(100.0, "Vendió el auto en marzo"), (200.0, "El doctor atiende los martes")]}


def index_of(tmp_path, notes, embedder=None, model="m"):
    def sources():
        return {n: (repr(texts), lambda t=texts: t) for n, texts in notes.items()}

    factory = (lambda: embedder) if embedder else None
    return mi.MemoryIndex(tmp_path / "memory.db", sources, factory, model)


async def texts(index, query, **kw):
    hits, _ = await index.search(query, **kw)
    return [h.text for h in hits]


@pytest.mark.asyncio
async def test_finds_by_meaning_what_no_word_shares(tmp_path, notes):
    assert await texts(index_of(tmp_path, notes), "¿qué pasó con el coche?") == []
    index = index_of(tmp_path, notes, FakeEmbedder())
    hits, meaning = await index.search("¿qué pasó con el coche?")
    assert meaning and hits[0] == mi.Hit("a", 100.0, "Vendió el auto en marzo")


@pytest.mark.asyncio
async def test_words_alone_ignore_accents_and_endings(tmp_path, notes):
    hits, meaning = await index_of(tmp_path, notes).search("doctores")
    assert not meaning and [h.text for h in hits] == ["El doctor atiende los martes"]
    assert await texts(index_of(tmp_path, notes), 'NOT "auto" OR (') == ["Vendió el auto en marzo"]


@pytest.mark.asyncio
async def test_changes_and_deletions_reach_the_next_search(tmp_path, notes):
    embedder = FakeEmbedder()
    index = index_of(tmp_path, notes, embedder)
    await index.search("auto")
    embedded = len(embedder.texts)
    notes["a"][0] = (100.0, "El auto sigue en venta")
    notes["b"] = [(300.0, "Cena de pizza")]
    assert "El auto sigue en venta" in await texts(index, "auto")
    assert len(embedder.texts) == embedded + 3
    del notes["a"]
    assert await texts(index, "auto") == ["Cena de pizza"]


@pytest.mark.asyncio
async def test_refresh_takes_out_what_was_deleted(tmp_path, notes):
    index = index_of(tmp_path, notes)
    await index.refresh()
    assert not index.path.exists()
    await index.search("auto")
    notes.clear()
    await index.refresh()
    with sqlite3.connect(index.path) as db:
        assert db.execute("SELECT count(*) FROM pieces").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM words").fetchone() == (0,)


@pytest.mark.asyncio
async def test_period(tmp_path, notes):
    notes["b"] = [(300.0, "Otro auto")]
    index = index_of(tmp_path, notes, FakeEmbedder())
    assert await texts(index, "coche", since=150, until=300) == ["El doctor atiende los martes"]
    assert (await texts(index, "coche", since=300))[0] == "Otro auto"
    assert await index.sources_between(150, None) == [("b", 300.0), ("a", 200.0)]
    assert await index.sources_between(None, 150) == [("a", 100.0)]


@pytest.mark.asyncio
async def test_a_slow_model_does_not_hold_the_answer(tmp_path, notes, monkeypatch):
    monkeypatch.setattr(mi, "VECTORS_WAIT_SECONDS", 0.05)
    ready = threading.Event()

    def slow():
        ready.wait(5)
        return FakeEmbedder()

    index = index_of(tmp_path, notes)
    index._embedder_factory = slow
    hits, meaning = await index.search("auto")
    assert not meaning and len(hits) == 1
    ready.set()
    await index._embedding
    assert (await index.search("coche"))[1]


@pytest.mark.asyncio
async def test_without_the_model_the_words_answer(tmp_path, notes):
    def broken():
        raise OSError("offline")

    index = index_of(tmp_path, notes)
    index._embedder_factory = broken
    hits, meaning = await index.search("auto")
    assert hits and not meaning and index._embedder_factory is None


@pytest.mark.asyncio
async def test_another_model_makes_its_own_vectors(tmp_path, notes):
    await index_of(tmp_path, notes, FakeEmbedder()).search("coche")
    other = FakeEmbedder()
    await index_of(tmp_path, notes, other, model="other").search("coche")
    assert len(other.texts) == 3


@pytest.mark.asyncio
async def test_an_unreadable_file_is_built_again(tmp_path, notes):
    index = index_of(tmp_path, notes)
    index.path.write_bytes(b"not a database" * 100)
    assert await texts(index, "auto") == ["Vendió el auto en marzo"]


def test_pieces_cut_between_sentences_and_lose_nothing():
    text = "Usuario: una frase corta.\nEurus: " + "Otra frase más larga. " * 40 + "x" * 1000
    cut = mi.pieces(text, 200)
    assert all(len(p) <= 200 for p in cut)
    assert "".join("".join(cut).split()) == "".join(text.split())
    assert mi.pieces("corto") == ["corto"] and mi.pieces("") == []


@pytest.mark.asyncio
async def test_an_index_from_before_is_cleaned_of_what_it_had_deleted(tmp_path):
    path = tmp_path / "memory.db"
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.executescript(
            "PRAGMA secure_delete = OFF; CREATE TABLE pieces (text TEXT);"
            "INSERT INTO pieces VALUES ('secreto'); DELETE FROM pieces; PRAGMA user_version = 1;"
        )
    assert b"secreto" in path.read_bytes()
    await mi.MemoryIndex(path, dict).search("algo")
    assert b"secreto" not in path.read_bytes()


@pytest.mark.asyncio
async def test_looking_at_the_index_never_creates_it(tmp_path, notes):
    index = index_of(tmp_path, notes, FakeEmbedder())
    assert index.status()["state"] == "none"
    assert index.sources_page(0, 10) == [] and index.pieces_page("a", 0, 10) == []
    assert not index.path.exists()
    index.path.write_bytes(b"not a database" * 100)
    assert index.status()["state"] == "none"


@pytest.mark.asyncio
async def test_build_and_rebuild(tmp_path, notes):
    notes["b"] = [(300.0, "Cena de pizza")]
    embedder = FakeEmbedder()
    index = index_of(tmp_path, notes, embedder)
    for rebuild in (False, True):
        await index.build(rebuild)
        assert index.status()["state"] == "indexing"
        await index._embedding
        status = index.status()
        assert (status["state"], status["sources"]) == ("ready", 2)
        assert (status["pieces"], status["vectors"]) == (3, 3)
    assert len(embedder.texts) == 6  # the second time, all of them again
    assert index.sources_page(0, 10) == [("b", 1, 1, 300.0), ("a", 2, 2, 200.0)]
    assert index.sources_page(1, 1) == [("a", 2, 2, 200.0)]
    assert index.pieces_page("a", 1, 10) == [(200.0, "El doctor atiende los martes", 1)]
    del notes["a"]
    await index.refresh()
    assert index.sources_page(0, 10) == [("b", 1, 1, 300.0)]


@pytest.mark.asyncio
async def test_progress_is_seen_while_it_reads(tmp_path):
    seen = []

    def read(name):
        seen.append(index.status())
        return [(1.0, name)]

    sources = {n: ("", lambda n=n: read(n)) for n in "ab"}
    index = mi.MemoryIndex(tmp_path / "memory.db", lambda: sources)
    await index.build()
    assert [(s["state"], s["read"], s["total"], s["pieces"]) for s in seen] == [
        ("indexing", 0, 2, 0),
        ("indexing", 1, 2, 1),
    ]


@pytest.mark.asyncio
async def test_a_model_that_fails_is_told(tmp_path, notes):
    def broken():
        raise OSError("offline")

    index = index_of(tmp_path, notes)
    index._embedder_factory = broken
    await index.build()
    await index._embedding
    status = index.status()
    assert status["state"] == "words" and status["pieces"] == 2
    assert status["log"][-1][1] == "warning" and "offline" in status["log"][-1][2]
    lines = len(index.log)
    await index.search("auto")
    assert len(index.log) == lines  # a search with nothing new leaves no line


@pytest.mark.asyncio
async def test_what_was_just_saved_is_found_before_it_has_a_vector(tmp_path):
    notes = {"old": [(float(i), f"Beimer pidió el auto {i}") for i in range(40)]}
    index = index_of(tmp_path, notes, FakeEmbedder())
    await index.search("auto")
    notes["archive"] = [(100.0, "La fruta favorita de Beimer es el plátano")]
    index._sync()  # its vector is still to be made
    hits, meaning = index._rank("fruta favorita de Beimer", mi._Scope(None, None), 6)
    assert meaning and hits[0].source == "archive"


@pytest.mark.asyncio
async def test_refresh_makes_the_vectors_of_what_is_new(tmp_path, notes):
    index = index_of(tmp_path, notes, FakeEmbedder())
    await index.search("auto")
    notes["b"] = [(300.0, "Cena de pizza")]
    await index.refresh()
    await index._embedding
    assert index.status()["vectors"] == 3


@pytest.mark.asyncio
async def test_a_repeated_text_is_embedded_once_and_found_once(tmp_path, notes):
    embedder = FakeEmbedder()
    notes["b"] = list(notes["a"])
    index = index_of(tmp_path, notes, embedder)
    await index.build()
    await index._embedding
    assert len(embedder.texts) == 2 and index.status()["vectors"] == 4
    notes["c"] = list(notes["a"])  # later on, its vector is taken from the others
    await index.build()
    await index._embedding
    assert len(embedder.texts) == 2 and index.status()["vectors"] == 6
    assert (await texts(index, "coche")).count("Vendió el auto en marzo") == 1


def test_what_all_the_pieces_share_does_not_count():
    common = [[1.0, 0.0, 0.1], [1.0, 0.0, -0.1]] * 30
    vectors = np.array([*common, [1.0, 0.5, 0.5]])
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    query = np.array([1.0, 0.3, 0.0]) / np.linalg.norm([1.0, 0.3, 0.0])
    assert np.argmax(vectors @ query) != 60
    centred_query, centred = mi._centred(query, vectors)
    assert np.argmax(centred @ centred_query) == 60
    same = np.ones((60, 3))
    assert not np.isnan(mi._centred(query, same)[1]).any()
