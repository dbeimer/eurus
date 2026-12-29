"""Embedders for the capability index (docs/tool-search.md)."""

from __future__ import annotations

import threading
from pathlib import Path

_loaded: dict[str, object] = {}  # by `embeddings_id`: tool search and memory share the model
_loading = threading.Lock()


def download(options: dict, folder: Path) -> None:
    """The ONNX file and tokenizer of `repo` into `folder`, when one of them is missing."""
    files = (options.get("file") or "onnx/model_quantized.onnx", "tokenizer.json")
    if all((folder / f).exists() for f in files):
        return
    from huggingface_hub import hf_hub_download

    from eurus.adapters.observability.logging import logger

    logger.info("embeddings | downloading {} into {}", options["repo"], folder)
    for name in files:
        hf_hub_download(options["repo"], name, local_dir=folder)


def build(options: dict, base: Path):
    """An embedder from `tool_search.embeddings`. `kind`: `onnx` (an ONNX encoder folder, e.g.
    multilingual-e5-small int8, downloaded from `repo` if missing) or `bert` (a
    sentence-transformers folder with `model.safetensors`, run in numpy; extra `embeddings`).
    A relative `path` is taken from `base`."""
    path = Path(options["path"])
    folder = path if path.is_absolute() else base / path
    if options["kind"] == "onnx" and options.get("repo"):
        download(options, folder)
    if not folder.exists():
        raise FileNotFoundError(f"tool_search.embeddings.path: {folder} does not exist")
    if options["kind"] == "bert":
        from eurus.adapters.embeddings.numpy_bert import NumpyBert

        return NumpyBert(folder)
    from eurus.adapters.embeddings.onnx_encoder import OnnxEncoder

    return OnnxEncoder(folder, file=options.get("file"), pooling=options.get("pooling", "cls"))


def factory(options: dict, base: Path):
    """`build` deferred, for `ToolSearch` and `MemoryIndex` to call in a thread (it may download
    and load a model). Loaded once per process."""

    def load():
        key = options["embeddings_id"]
        with _loading:
            if key not in _loaded:
                _loaded[key] = build(options["embeddings"], base)
            return _loaded[key]

    return load
