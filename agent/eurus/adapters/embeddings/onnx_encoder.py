"""Sentence embeddings from an ONNX encoder, e.g. the int8 `multilingual-e5-small` (the
default, 384 dims, ~130 MB, ~3 ms a request on Apple Silicon) or `bge-m3` (1024 dims,
~570 MB, ~17 ms). Uses the export's `sentence_embedding` output when it has one; otherwise
pools `last_hidden_state` (the first output): `cls` (bge-m3) or `mean` (e5). Needs the
optional extra `embeddings` (`tokenizers`); `onnxruntime` is a core dependency."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import numpy as np


class OnnxEncoder:
    def __init__(
        self,
        folder: str | Path,
        file: str | None = None,
        pooling: str = "cls",
        max_tokens: int = 128,
        threads: int = 4,
    ) -> None:
        import onnxruntime as ort
        from tokenizers import Tokenizer

        folder = Path(folder)
        if file is None:  # the folder of a Docker/optimum export, or onnx/ of a hub repo
            candidates = ["model_quantized.onnx", "onnx/model_quantized.onnx", "model.onnx",
                          "onnx/model.onnx"]  # fmt: skip
            file = next((f for f in candidates if (folder / f).exists()), candidates[0])
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads
        self.session = ort.InferenceSession(
            str(folder / file), opts, providers=["CPUExecutionProvider"]
        )
        outputs = [o.name for o in self.session.get_outputs()]
        self.output = "sentence_embedding" if "sentence_embedding" in outputs else outputs[0]
        self.inputs = {i.name for i in self.session.get_inputs()}
        if pooling not in ("cls", "mean"):
            raise ValueError("pooling: cls or mean")
        self.pooling = pooling
        self.tok = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tok.enable_truncation(max_tokens)

    def embed(self, texts: Sequence[str]) -> list[np.ndarray]:
        out = []
        for text in texts:
            ids = np.array([self.tok.encode(text).ids], dtype=np.int64)
            feed = {"input_ids": ids, "attention_mask": np.ones_like(ids)}
            if "token_type_ids" in self.inputs:
                feed["token_type_ids"] = np.zeros_like(ids)
            (v,) = self.session.run([self.output], {k: feed[k] for k in self.inputs if k in feed})
            v = v[0]
            if v.ndim == 2:  # token states: pool them
                v = v[0] if self.pooling == "cls" else v.mean(0)
            out.append(v / np.linalg.norm(v))
        return out

    @staticmethod
    def stack(vectors) -> np.ndarray:
        return np.asarray(vectors, dtype=np.float32)

    @staticmethod
    def dot(query, stacked: np.ndarray) -> np.ndarray:
        return stacked @ np.asarray(query, dtype=np.float32)
