"""Tool search benchmark: rank the catalog for each query and score the expected tools.

    uv run --extra embeddings python evals/tool_search/bench.py [--model DIR] [--json OUT]

Without `--model` only the lexical configurations run. Metrics per configuration:
success@k (every expected tool in the top k), recall@5, MRR of the first expected tool,
latency per query, and the tokens the top-5 signatures cost next to the full catalog.
See docs/capability-index.md for the results and how to read them."""

from __future__ import annotations

import argparse
import json
import pathlib
import statistics
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1]))

import catalog_mcp  # noqa: E402
import queries as Q  # noqa: E402

from eurus.application.capability_index import (  # noqa: E402
    Capability,
    CapabilityIndex,
    ToolGraph,
)

SKILLS = HERE.parents[1] / "eurus" / "skills"

# Declared follow-ups: a tool that usually comes right after another one.
FOLLOWS = [
    ("client_canvas_show", "client_canvas_write"),
    ("acp_create_session", "acp_send"),
    ("acp_list_history", "acp_load_session"),
    ("client_mcp_test", "client_mcp_enable"),
    ("client_mcp_add", "client_mcp_test"),
    ("flow_list", "flow_run"),
    ("terminal_open", "terminal_read"),
    ("skills_list", "skill_view"),
    ("skill_view", "skill_run"),
    ("client_content_show", "reading"),
    ("script_run", "web_search"),
]


def skill_caps() -> list[Capability]:
    out = []
    for path in sorted(SKILLS.rglob("SKILL.md")):
        front = path.read_text(encoding="utf-8").split("---")[1]
        meta = dict(line.split(":", 1) for line in front.splitlines() if ":" in line)
        name = meta["name"].strip()
        out.append(
            Capability(f"skill:{name}", meta["description"].strip(), kind="skill", origin="skill")
        )
    return out


def catalog(examples: dict | None) -> list[Capability]:
    raw = json.loads((HERE / "catalog_eurus.json").read_text()) + catalog_mcp.tools()
    caps = []
    for t in raw:
        props = t.get("parameters", {}).get("properties", {})
        params = {k: str(v.get("description", "")) for k, v in props.items()}
        caps.append(
            Capability(
                t["name"],
                t["description"],
                params=params,
                context=t.get("context"),
                origin=t.get("origin", ""),
            )
        )
    caps += skill_caps()
    if examples:
        caps = [
            Capability(
                c.name,
                c.description,
                c.kind,
                c.params,
                c.context,
                c.origin,
                tuple(examples.get(c.name, {}).get("keywords", ())),
                tuple(examples.get(c.name, {}).get("examples", ())),
            )
            for c in caps
        ]
    return caps


def tok_count(text: str) -> int:
    """Token proxy: characters / 4, the same for every configuration (no tokenizer download)."""
    return len(text) // 4


def full_schema_tokens(caps) -> int:
    raw = json.loads((HERE / "catalog_eurus.json").read_text()) + catalog_mcp.tools()
    return tok_count(json.dumps(raw, ensure_ascii=False)) + tok_count(
        "\n".join(c.signature() for c in caps if c.kind == "skill")
    )


def hit(expected: str, names: list[str]) -> bool:
    return any(alt in names for alt in expected.split("|"))


def evaluate(index: CapabilityIndex, qs: list[dict], use_state: bool = True) -> dict:
    succ = {k: 0 for k in (1, 3, 5, 8, 10)}
    recall5, rr, lat, sig_tokens, fails = [], [], [], [], []
    for q in qs:
        t = time.perf_counter()
        ranking = [n for n, _ in index.ranking(q["q"], q["state"] if use_state else {})]
        lat.append((time.perf_counter() - t) * 1000)
        for k in succ:
            succ[k] += all(hit(e, ranking[:k]) for e in q["expect"])
        recall5.append(sum(hit(e, ranking[:5]) for e in q["expect"]) / len(q["expect"]))
        ranks = [i for i, n in enumerate(ranking) if any(hit(e, [n]) for e in q["expect"])]
        rr.append(1 / (ranks[0] + 1) if ranks else 0.0)
        sig_tokens.append(tok_count("\n".join(index.caps[n].signature() for n in ranking[:5])))
        if not all(hit(e, ranking[:5]) for e in q["expect"]):
            fails.append({"q": q["q"], "expect": q["expect"], "top5": ranking[:5]})
    n = len(qs)
    return {
        **{f"success@{k}": round(v / n, 3) for k, v in succ.items()},
        "recall@5": round(sum(recall5) / n, 3),
        "mrr": round(sum(rr) / n, 3),
        "p50_ms": round(statistics.median(lat), 2),
        "p95_ms": round(sorted(lat)[int(0.95 * n) - 1], 2),
        "top5_tokens": round(statistics.mean(sig_tokens)),
        "fails": fails,
    }


def baseline(path: pathlib.Path, qs: list[dict]) -> dict | None:
    """The LLM picked tools with the whole catalog in context: exact hits per query."""
    if not path.exists():
        return None
    picks = json.loads(path.read_text())
    ok = sum(all(hit(e, picks.get(str(i), [])) for e in q["expect"]) for i, q in enumerate(qs))
    return {"success": round(ok / len(qs), 3)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", help="sentence-transformers folder for NumpyBert")
    ap.add_argument("--onnx", help="folder with an ONNX encoder (sentence_embedding output)")
    ap.add_argument("--label", default="MiniLM", help="name of the dense model in the table")
    ap.add_argument("--examples", default=str(HERE / "examples.json"))
    ap.add_argument("--baseline", default=str(HERE / "baseline_haiku.json"))
    ap.add_argument("--json", help="write the full results here")
    ap.add_argument("--vectors", help="vector cache (default: .vectors-<label>.json here)")
    args = ap.parse_args()
    args.vectors = args.vectors or str(HERE / f".vectors-{args.label}.json")

    ex_path = pathlib.Path(args.examples)
    examples = json.loads(ex_path.read_text()) if ex_path.exists() else None
    qs = Q.queries()
    plain, rich = catalog(None), catalog(examples)
    graph_rich = ToolGraph.build(rich, follows=FOLLOWS)
    graph_plain = ToolGraph.build(plain, follows=FOLLOWS)

    embedder = None
    vectors: dict = {}
    if args.model or args.onnx:
        if args.onnx:
            from eurus.adapters.embeddings.onnx_encoder import OnnxEncoder

            embedder = OnnxEncoder(args.onnx)
        else:
            from eurus.adapters.embeddings.numpy_bert import NumpyBert

            embedder = NumpyBert(args.model)
        vp = pathlib.Path(args.vectors)
        if vp.exists():
            vectors = json.loads(vp.read_text())

    configs: dict[str, CapabilityIndex] = {
        "S1 lexical (BM25)": CapabilityIndex(plain, state_gate=False, with_examples=False),
        "S1+ lexical + examples": CapabilityIndex(rich, state_gate=False),
        "S3 lexical + examples + graph + state": CapabilityIndex(rich, graph=graph_rich),
    }
    if embedder is not None:

        def dense(caps, with_examples, **kw):
            idx = CapabilityIndex(
                caps, embedder=embedder, with_examples=with_examples, vectors=vectors, **kw
            )
            vectors.update({k: list(map(float, v)) for k, v in idx.dense.cache.items()})
            return idx

        d_plain = dense(plain, False, state_gate=False)
        d_plain.rankers = [d_plain.dense]  # dense alone
        d_rich = dense(rich, True, state_gate=False)
        d_rich.rankers = [d_rich.dense]
        d_graph = dense(rich, True, graph=graph_rich)
        d_graph.rankers = [d_graph.dense]
        configs |= {
            f"S2 dense ({args.label})": d_plain,
            "S2+ dense + examples": d_rich,
            "S2+G dense + examples + graph + state": d_graph,
            "S4 hybrid RRF (plain)": dense(plain, False, state_gate=False),
            "S4+ hybrid RRF + examples": dense(rich, True, state_gate=False),
            "S5 hybrid + examples + graph + state": dense(rich, True, graph=graph_rich),
            "S5- hybrid + graph + state (no examples)": dense(plain, False, graph=graph_plain),
        }
        pathlib.Path(args.vectors).write_text(json.dumps(vectors))

    results = {name: evaluate(idx, qs) for name, idx in configs.items()}
    full = full_schema_tokens(plain)
    print(
        f"catalog: {len(plain)} capabilities, {len(qs)} queries, "
        f"full schemas ≈ {full} tokens, examples: {'yes' if examples else 'no'}"
    )
    cols = [
        "success@1",
        "success@3",
        "success@5",
        "success@8",
        "recall@5",
        "mrr",
        "p50_ms",
        "p95_ms",
        "top5_tokens",
    ]
    print(f"{'configuration':44s} " + " ".join(f"{c:>10s}" for c in cols))
    for name, r in results.items():
        print(f"{name:44s} " + " ".join(f"{r[c]:>10}" for c in cols))
    b = baseline(pathlib.Path(args.baseline), qs)
    if b:
        print(
            f"baseline: LLM with the whole catalog in context → success {b['success']} "
            f"(≈ {full} tokens of schemas every turn)"
        )
    if args.json:
        pathlib.Path(args.json).write_text(
            json.dumps(
                {"full_tokens": full, "baseline": b, "results": results},
                indent=1,
                ensure_ascii=False,
            )
        )


if __name__ == "__main__":
    main()
