"""Hybrid tool search: options, the background dense index, fallbacks and the adapters."""

import asyncio

import pytest

from eurus.agent import tool_search as ts
from eurus.agent.agent import EurusVoiceAgent
from eurus.config.settings import ConfigurationError, tool_search_options


class FakeEmbedder:
    """Two dimensions: terminal-ish and anything else."""

    def embed(self, texts):
        return [(1.0, 0.0) if "terminal" in t.lower() else (0.0, 1.0) for t in texts]


def test_embeddings_options_are_validated_and_name_their_cache():
    options = tool_search_options({"embeddings": {"path": "storage/models/bge-m3"}})
    assert options["embeddings"] == {
        "kind": "onnx",
        "pooling": "cls",
        "file": None,
        "path": "storage/models/bge-m3",
    }
    assert options["embeddings_id"] == "onnx-storage-models-bge-m3"
    assert options["dense_ranking"]["spread"] == 0.25
    assert tool_search_options({})["embeddings_id"] == ""
    for bad in (
        {"embeddings": {"kind": "x", "path": "p"}},
        {"embeddings": {"path": ""}},
        {"embeddings": {"path": "p", "pooling": "max"}},
        {"embeddings": {"path": "p", "extra": 1}},
        {"dense_ranking": {"seeds": -1}},
    ):
        with pytest.raises(ConfigurationError):
            tool_search_options(bad)


@pytest.mark.asyncio
async def test_lexical_first_then_the_hybrid_index_replaces_it(tmp_path, monkeypatch):
    monkeypatch.setattr(ts, "VECTORS_DIR", tmp_path)
    options = tool_search_options({"enabled": True, "core": ["get_time"]})
    options["embeddings_id"] = "fake"
    agent = EurusVoiceAgent(tool_search=options, embedder_factory=FakeEmbedder)
    await agent.rebuild()
    assert agent.search.index.dense is None  # usable at once, lexical
    await agent.search._dense
    assert agent.search.index.dense is not None
    assert (tmp_path / "fake.json").exists()  # the next start reuses the vectors
    block = await agent.search.block_async("abre una terminal", agent.registry.active)
    assert "terminal" in block


@pytest.mark.asyncio
async def test_a_broken_model_leaves_the_lexical_index(tmp_path, monkeypatch):
    monkeypatch.setattr(ts, "VECTORS_DIR", tmp_path)

    def broken():
        raise FileNotFoundError("no model")

    agent = EurusVoiceAgent(
        tool_search=tool_search_options({"enabled": True}), embedder_factory=broken
    )
    await agent.rebuild()
    await agent.search._dense
    assert agent.search.index is not None and agent.search.index.dense is None
    assert agent.search._embedder_factory is None  # not retried on every rebuild
    await asyncio.sleep(0)


def test_build_needs_an_existing_folder(tmp_path):
    from eurus.adapters import embeddings

    assert embeddings.build(None, tmp_path) is None
    with pytest.raises(FileNotFoundError):
        embeddings.build({"kind": "onnx", "path": "missing"}, tmp_path)
