"""End to end: retrieval + the model's choice among core tools and the found ones.

    uv run --extra embeddings python evals/tool_search/e2e.py emit OUT.txt [--onnx DIR]
    uv run python evals/tool_search/e2e.py score ANSWERS.json

`emit` writes, per query, what the model would see with tool search on: the core tools and
the <tools_for_this_request> block. A model answers with the tool it would call (a core
tool, or the name passed to tool_call); `score` counts the queries whose expected tools
were all chosen, to compare with the baseline that saw the whole catalog."""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1]))

import bench  # noqa: E402
import catalog_mcp  # noqa: E402
import queries as Q  # noqa: E402

from eurus.agent.tool_search import FOLLOWS, render  # noqa: E402
from eurus.application.capability_index import (  # noqa: E402
    STATE_KEYS,
    CapabilityIndex,
    ToolGraph,
)
from eurus.config.settings import TOOL_SEARCH_CORE  # noqa: E402

# Preset per mode (sweep.py, tune half): lexical vs hybrid with bge-m3.
PRESETS = {
    "lexical": {"seeds": 2, "spread": 0.5, "boost": 1.5, "penalty": 0.5, "lexical_weight": 1.0},
    "hybrid": {"seeds": 2, "spread": 0.25, "boost": 1.0, "penalty": 0.75, "lexical_weight": 0.5},
}
LIVE = {  # context → its tools, published directly while the signal is on
    "acp_sessions": {"acp_send", "acp_cancel", "acp_end_session", "acp_list_sessions",
                     "acp_get_options", "acp_set_option", "bridge"},
    "permission": {"permission_choose", "permission_describe"},
}  # fmt: skip


def emit(out: str, onnx: str | None) -> None:
    examples = json.loads((HERE / "examples.json").read_text())
    caps = bench.catalog(examples)
    raw = json.loads((HERE / "catalog_eurus.json").read_text()) + catalog_mcp.tools()
    schemas = {t["name"]: t for t in raw}
    core = [c for c in caps if c.name in TOOL_SEARCH_CORE]
    found = [c for c in caps if c.name not in TOOL_SEARCH_CORE]
    embedder, mode = None, "lexical"
    if onnx:
        from eurus.adapters.embeddings.onnx_encoder import OnnxEncoder

        embedder, mode = OnnxEncoder(onnx), "hybrid"
    p = PRESETS[mode]
    graph = ToolGraph.build(found, follows=FOLLOWS)
    expand = graph.expand
    graph.expand = lambda r: expand(r, seeds=p["seeds"], spread=p["spread"])
    index = CapabilityIndex(
        found,
        embedder=embedder,
        graph=graph,
        weights=None if embedder is None else [p["lexical_weight"], 1.0],
    )
    index.gate.boost, index.gate.penalty = p["boost"], p["penalty"]
    lines = ["Core tools (always available):"]
    lines += [f"- {c.signature()}" for c in core] + [
        "- tool_call(name, arguments)",
        "- tool_find(query)",
        "",
    ]
    for i, q in enumerate(Q.queries()):
        state = {k: v for k, v in q["state"].items()}
        live = set().union(*(LIVE.get(k, set()) for k in state))
        hits = [h.capability for h in index.search(q["q"], state, 8)]
        hits = [h for h in hits if h.name not in live]
        extra = "".join(f"\n- {n} (live)" for n in sorted(live))
        note = f" [state: {', '.join(state)}]" if state else ""
        lines.append(f"### {i}{note}\nUser: {q['q']}{extra}\n{render(hits, schemas)}\n")
    pathlib.Path(out).write_text("\n".join(lines))
    print(f"{mode}: wrote {out}")
    _ = STATE_KEYS


def score(path: str) -> None:
    answers = json.loads(pathlib.Path(path).read_text())
    qs = Q.queries()
    ok = 0
    for i, q in enumerate(qs):
        picks = list(answers.get(str(i), []))
        if "skill_view" in picks:  # a skill line is opened with skill_view
            picks += [a for e in q["expect"] for a in e.split("|") if a.startswith("skill:")]
        ok += all(bench.hit(e, picks) for e in q["expect"])
    print(f"{path}: success {ok / len(qs):.3f} ({ok}/{len(qs)})")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["emit", "score"])
    ap.add_argument("path")
    ap.add_argument("--onnx")
    a = ap.parse_args()
    emit(a.path, a.onnx) if a.cmd == "emit" else score(a.path)
