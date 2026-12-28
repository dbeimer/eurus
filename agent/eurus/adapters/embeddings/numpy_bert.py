"""Sentence embeddings with a BERT encoder written in numpy (no torch, no ONNX export).

Loads a sentence-transformers folder (`config.json`, `model.safetensors`, `tokenizer.json`),
e.g. `paraphrase-multilingual-MiniLM-L12-v2` (384 dims, 50+ languages). Mean pooling and
L2 normalisation, as that model was trained. Needs the optional extra `embeddings`
(`tokenizers`, `safetensors`). A short request takes ~10-25 ms on CPU."""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from pathlib import Path

import numpy as np

_GELU = math.sqrt(2 / math.pi)


class NumpyBert:
    def __init__(self, folder: str | Path, max_tokens: int = 128) -> None:
        from safetensors.numpy import load_file
        from tokenizers import Tokenizer

        folder = Path(folder)
        cfg = json.loads((folder / "config.json").read_text())
        raw = load_file(str(folder / "model.safetensors"))
        w = {
            k.removeprefix("bert.").removeprefix("model."): v.astype(np.float32)
            for k, v in raw.items()
        }
        self.heads = cfg["num_attention_heads"]
        self.eps = cfg["layer_norm_eps"]
        self.layers = []
        for i in range(cfg["num_hidden_layers"]):
            p = f"encoder.layer.{i}."
            qkv_w = np.concatenate(
                [w[p + f"attention.self.{n}.weight"].T for n in ("query", "key", "value")], axis=1
            )
            qkv_b = np.concatenate(
                [w[p + f"attention.self.{n}.bias"] for n in ("query", "key", "value")]
            )
            self.layers.append(
                (
                    qkv_w,
                    qkv_b,
                    w[p + "attention.output.dense.weight"].T,
                    w[p + "attention.output.dense.bias"],
                    w[p + "attention.output.LayerNorm.weight"],
                    w[p + "attention.output.LayerNorm.bias"],
                    w[p + "intermediate.dense.weight"].T,
                    w[p + "intermediate.dense.bias"],
                    w[p + "output.dense.weight"].T,
                    w[p + "output.dense.bias"],
                    w[p + "output.LayerNorm.weight"],
                    w[p + "output.LayerNorm.bias"],
                )
            )
        self.word = w["embeddings.word_embeddings.weight"]
        self.pos = w["embeddings.position_embeddings.weight"]
        self.type0 = w["embeddings.token_type_embeddings.weight"][0]
        self.ln = (w["embeddings.LayerNorm.weight"], w["embeddings.LayerNorm.bias"])
        self.tok = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tok.enable_truncation(max_tokens)

    def _norm(self, x, g, b):
        m = x.mean(-1, keepdims=True)
        v = ((x - m) ** 2).mean(-1, keepdims=True)
        return (x - m) / np.sqrt(v + self.eps) * g + b

    def _one(self, text: str) -> np.ndarray:
        ids = np.array(self.tok.encode(text).ids)
        n = len(ids)
        x = self._norm(self.word[ids] + self.pos[:n] + self.type0, *self.ln)
        d = x.shape[-1]
        hd = d // self.heads
        for qkv_w, qkv_b, o_w, o_b, g1, b1, i_w, i_b, f_w, f_b, g2, b2 in self.layers:
            qkv = (x @ qkv_w + qkv_b).reshape(n, 3, self.heads, hd).transpose(1, 2, 0, 3)
            q, k, v = qkv[0], qkv[1], qkv[2]
            a = q @ k.transpose(0, 2, 1) / math.sqrt(hd)
            a = np.exp(a - a.max(-1, keepdims=True))
            a /= a.sum(-1, keepdims=True)
            o = (a @ v).transpose(1, 0, 2).reshape(n, d)
            x = self._norm(x + o @ o_w + o_b, g1, b1)
            h = x @ i_w + i_b
            h = 0.5 * h * (1 + np.tanh(_GELU * (h + 0.044715 * h**3)))
            x = self._norm(x + h @ f_w + f_b, g2, b2)
        v = x.mean(0)
        return v / np.linalg.norm(v)

    def embed(self, texts: Sequence[str]) -> list[np.ndarray]:
        return [self._one(t) for t in texts]

    @staticmethod
    def stack(vectors) -> np.ndarray:
        return np.asarray(vectors, dtype=np.float32)

    @staticmethod
    def dot(query, stacked: np.ndarray) -> np.ndarray:
        return stacked @ np.asarray(query, dtype=np.float32)
