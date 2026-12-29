"""eurus/adapters/memory_index.py: kept up to date from its sources, by words and by meaning."""

import sqlite3
import threading

import pytest

from eurus.adapters import memory_index as mi

CONCEPTS = (("coche", "auto", "vehículo"), ("médico", "doctor", "consulta"), ("pizza", "cena"))


class FakeEmbedder:
    """One axis per concept: words of the same one are close without sharing a letter."""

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


@pytest.fixture
def notes():
    """Mutable sources: name → list of (at, text)."""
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
    # Two new pieces and the query: what did not change keeps its vector.
    assert len(embedder.texts) == embedded + 3
    del notes["a"]
    assert await texts(index, "auto") == ["Cena de pizza"]


@pytest.mark.asyncio
async def test_refresh_takes_out_what_was_deleted(tmp_path, notes):
    index = index_of(tmp_path, notes)
    await index.refresh()
    assert not index.path.exists()  # nobody has searched yet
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
    assert await index.between(150, None) == [("b", 300.0), ("a", 200.0)]
    assert await index.between(None, 150) == [("a", 100.0)]


@pytest.mark.asyncio
async def test_a_slow_model_does_not_hold_the_answer(tmp_path, notes, monkeypatch):
    monkeypatch.setattr(mi, "WAIT", 0.05)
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
