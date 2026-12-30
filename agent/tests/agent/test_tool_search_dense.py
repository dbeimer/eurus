"""Tool search model: options, the background index, no words-only fallback, the download."""

import pytest

from eurus.agent import tool_search as ts
from eurus.agent.agent import EurusVoiceAgent
from eurus.config.settings import ConfigurationError, tool_search_options


class FakeEmbedder:
    """Two dimensions: terminal-ish and anything else."""

    def embed(self, texts):
        return [(1.0, 0.0) if "terminal" in t.lower() else (0.0, 1.0) for t in texts]


def _names(agent):
    return {t.id for t in agent.tools}


def test_embeddings_options_default_to_e5_small_and_name_their_cache():
    options = tool_search_options({})
    assert options["embeddings"]["repo"] == "Xenova/multilingual-e5-small"
    assert options["embeddings"]["pooling"] == "mean"
    assert options["embeddings_id"] == "onnx-storage-models-e5-small"
    own = tool_search_options({"embeddings": {"path": "storage/models/bge-m3"}})
    assert own["embeddings"] == {
        "kind": "onnx",
        "pooling": "cls",
        "file": None,
        "repo": None,
        "path": "storage/models/bge-m3",
    }
    assert own["ranking"]["spread"] == 0.25
    for bad in (
        {"embeddings": None},
        {"embeddings": {"kind": "x", "path": "p"}},
        {"embeddings": {"path": ""}},
        {"embeddings": {"repo": "r"}},
        {"embeddings": {"path": "p", "pooling": "max"}},
        {"embeddings": {"path": "p", "extra": 1}},
        {"ranking": {"seeds": -1}},
        {"dense_ranking": {}},
    ):
        with pytest.raises(ConfigurationError):
            tool_search_options(bad)


@pytest.mark.asyncio
async def test_every_tool_until_the_index_is_ready_then_only_the_core(tmp_path, monkeypatch):
    monkeypatch.setattr(ts, "VECTORS_DIR", tmp_path)
    options = tool_search_options({"enabled": True, "core": ["get_time"]})
    agent = EurusVoiceAgent(tool_search=options, embedder_factory=FakeEmbedder)
    await agent.rebuild()
    assert not agent.search.ready and "skills_list" in _names(agent)  # never words only
    assert "tool_call" not in _names(agent)
    await agent.search._dense
    await agent._ready_task  # the index asks the agent to republish
    assert agent.search.ready and _names(agent) == {
        "get_time",
        "state",
        "tool_call",
        "tool_find",
        "tool_load",
    }
    assert (tmp_path / f"{options['embeddings_id']}.json").exists()  # reused next start
    block = await agent.search.block_async("abre una terminal", agent.registry.active)
    assert "terminal" in block


@pytest.mark.asyncio
async def test_a_broken_model_keeps_every_tool_published(tmp_path, monkeypatch):
    monkeypatch.setattr(ts, "VECTORS_DIR", tmp_path)

    def broken():
        raise FileNotFoundError("no model")

    agent = EurusVoiceAgent(
        tool_search=tool_search_options({"enabled": True}), embedder_factory=broken
    )
    await agent.rebuild()
    await agent.search._dense
    assert not agent.search.ready and agent.search.index is None
    assert "skills_list" in _names(agent) and "tool_call" not in _names(agent)
    assert agent.search._embedder_factory is None  # not retried on every rebuild


def test_build_downloads_a_missing_model_once(tmp_path, monkeypatch):
    import huggingface_hub

    from eurus.adapters import embeddings
    from eurus.adapters.embeddings import onnx_encoder

    got = []

    def fake_download(repo, name, local_dir):
        got.append((repo, name))
        (local_dir / name).parent.mkdir(parents=True, exist_ok=True)
        (local_dir / name).write_text("x")

    monkeypatch.setattr(huggingface_hub, "hf_hub_download", fake_download)
    monkeypatch.setattr(onnx_encoder, "OnnxEncoder", lambda folder, **kw: ("encoder", folder))
    options = tool_search_options({})["embeddings"]
    assert embeddings.build(options, tmp_path) == ("encoder", tmp_path / "storage/models/e5-small")
    assert got == [
        ("Xenova/multilingual-e5-small", "onnx/model_quantized.onnx"),
        ("Xenova/multilingual-e5-small", "tokenizer.json"),
    ]
    embeddings.build(options, tmp_path)
    assert len(got) == 2  # already there
    with pytest.raises(FileNotFoundError):  # no repo: the folder must exist
        embeddings.build({"kind": "onnx", "path": "missing", "repo": None}, tmp_path)
