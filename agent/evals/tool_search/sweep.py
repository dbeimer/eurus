"""Tune graph, state gate and fusion weights on half the queries; report on the other half.

    uv run --extra embeddings python evals/tool_search/sweep.py [--model DIR | --onnx DIR]

Even-numbered queries choose the parameters, odd-numbered ones measure them, so the table
shows what the choice does on queries it never saw."""

from __future__ import annotations

import argparse
import itertools
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1]))

import bench  # noqa: E402
import queries as Q  # noqa: E402

from eurus.application.capability_index import CapabilityIndex, StateGate, ToolGraph  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model")
    ap.add_argument("--onnx")
    ap.add_argument("--label", default="lexical")
    args = ap.parse_args()
    examples = json.loads((HERE / "examples.json").read_text())
    caps = bench.catalog(examples)
    qs = Q.queries()
    tune, test = qs[0::2], qs[1::2]
    embedder, vectors = None, {}
    if args.onnx:
        from eurus.adapters.embeddings.onnx_encoder import OnnxEncoder

        embedder = OnnxEncoder(args.onnx)
    elif args.model:
        from eurus.adapters.embeddings.numpy_bert import NumpyBert

        embedder = NumpyBert(args.model)
    if embedder is not None:  # each query is embedded once for the whole grid
        raw, memo = embedder.embed, {}

        def embed(texts, raw=raw, memo=memo):
            missing = [t for t in texts if t not in memo]
            memo.update(zip(missing, raw(missing), strict=True) if missing else ())
            return [memo[t] for t in texts]

        embedder.embed = embed
    vp = HERE / f".vectors-{args.label}.json"
    if embedder is not None and vp.exists():
        vectors = json.loads(vp.read_text())
    index = CapabilityIndex(caps, embedder=embedder, vectors=vectors)
    base_rankers = list(index.rankers)

    grid = {
        "seeds": [2, 3],
        "spread": [0.0, 0.25, 0.5],
        "boost": [1.0, 1.5],
        "penalty": [0.5, 0.75, 1.0],
        "lex_w": [1.0] if embedder is None else [0.5, 1.0, 1.5],
    }
    best, rows = None, []
    for seeds, spread, boost, penalty, lex_w in itertools.product(*grid.values()):
        graph = ToolGraph.build(caps, follows=bench.FOLLOWS)
        expand = graph.expand
        graph.expand = lambda r, e=expand, s=seeds, sp=spread: e(r, seeds=s, spread=sp)
        index.graph = graph if spread else None
        index.gate = StateGate(caps, boost=boost, penalty=penalty)
        index.rankers = base_rankers
        index.weights = None if embedder is None else [lex_w, 1.0]
        score = bench.evaluate(index, tune)
        key = (score["success@8"], score["success@5"], score["mrr"])
        rows.append((key, (seeds, spread, boost, penalty, lex_w)))
        if best is None or key > best[0]:
            best = (key, (seeds, spread, boost, penalty, lex_w))
    seeds, spread, boost, penalty, lex_w = best[1]
    print(
        f"[{args.label}] best on tune half: seeds={seeds} spread={spread} boost={boost} "
        f"penalty={penalty} lex_w={lex_w} → {best[0]}"
    )
    for label, (sd, sp, bo, pe, lw) in [
        ("default (seeds 3, spread .5, 1.5/.5)", (3, 0.5, 1.5, 0.5, 1.0)),
        ("no graph, no gate", (3, 0.0, 1.0, 1.0, 1.0)),
        ("tuned", (seeds, spread, boost, penalty, lex_w)),
    ]:
        graph = ToolGraph.build(caps, follows=bench.FOLLOWS)
        expand = graph.expand
        graph.expand = lambda r, e=expand, s=sd, spr=sp: e(r, seeds=s, spread=spr)
        index.graph = graph if sp else None
        index.gate = StateGate(caps, boost=bo, penalty=pe)
        index.weights = None if embedder is None else [lw, 1.0]
        r = bench.evaluate(index, test)
        print(
            f"  test half · {label:38s} s@1 {r['success@1']:.3f}  s@5 {r['success@5']:.3f}  "
            f"s@8 {r['success@8']:.3f}  mrr {r['mrr']:.3f}"
        )


if __name__ == "__main__":
    main()
