"""Embedders for the capability index (docs/tool-search.md). Optional extra `embeddings`."""

from __future__ import annotations

from pathlib import Path


def build(options: dict | None, base: Path):
    """An embedder from `tool_search.embeddings`, or None for lexical only. `kind`: `onnx`
    (an ONNX encoder folder, e.g. multilingual-e5-small int8) or `bert` (a
    sentence-transformers folder with `model.safetensors`, run in numpy).
    A relative `path` is taken from `base`."""
    if not options:
        return None
    path = Path(options["path"])
    folder = path if path.is_absolute() else base / path
    if not folder.exists():
        raise FileNotFoundError(f"tool_search.embeddings.path: {folder} does not exist")
    if options["kind"] == "bert":
        from eurus.adapters.embeddings.numpy_bert import NumpyBert

        return NumpyBert(folder)
    from eurus.adapters.embeddings.onnx_encoder import OnnxEncoder

    return OnnxEncoder(folder, file=options.get("file"), pooling=options.get("pooling", "cls"))


def factory(options: dict, base: Path):
    """`build` deferred, for `ToolSearch` to call in a thread (it loads a model); None when
    `tool_search.embeddings` is not set (lexical only)."""
    embeddings = options.get("embeddings")
    if not embeddings:
        return None
    return lambda: build(embeddings, base)
