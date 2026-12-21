"""What the model receives every turn, with tool search off and on, in the real agent.

    uv run python evals/tool_search/agent_tokens.py [ONNX_DIR]

Client and synthetic MCP tools are published as raw tools from the catalog; tokens are
characters / 4 (the same proxy as bench.py)."""

from __future__ import annotations

import asyncio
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
from livekit.agents import function_tool, llm  # noqa: E402

from eurus.adapters.livekit.tool_server import schema_of  # noqa: E402
from eurus.agent.agent import EurusVoiceAgent  # noqa: E402
from eurus.config.settings import tool_search_options  # noqa: E402


def raw_tool(entry: dict):
    async def run(raw_arguments: dict) -> str:
        return "ok"

    schema = {
        "name": entry["name"],
        "description": entry["description"],
        "parameters": entry.get("parameters") or {"type": "object", "properties": {}},
    }
    return function_tool(run, raw_schema=schema)


def tokens(text: str) -> int:
    return len(text) // 4


async def measure(enabled: bool, onnx: str | None = None) -> dict:
    options = {"enabled": enabled}
    factory = None
    if onnx:
        from eurus.adapters import embeddings

        options["embeddings"] = {"kind": "onnx", "path": onnx}
        factory = lambda: embeddings.build({"kind": "onnx", "path": onnx}, HERE)  # noqa: E731
    agent = EurusVoiceAgent(tool_search=tool_search_options(options), embedder_factory=factory)
    catalog = json.loads((HERE / "catalog_eurus.json").read_text())
    agent.client_tools = [raw_tool(t) for t in catalog if t.get("origin") == "client"]
    agent.mcp_tools = [raw_tool(t) for t in catalog_mcp.tools()]
    await agent.rebuild()
    if factory is not None:
        t = time.perf_counter()
        await agent.search._dense
        print(f"hybrid index ready in {time.perf_counter() - t:.1f} s")
    schemas = json.dumps([schema_of(t) for t in agent.tools], ensure_ascii=False)
    out = {
        "published_tools": len(agent.tools),
        "schema_tokens": tokens(schemas),
        "instruction_tokens": tokens(agent.instructions),
    }
    if enabled:
        lat, block = [], []
        for q in Q.queries():
            ctx = llm.ChatContext.empty()
            ctx.add_message(role="user", content=q["q"])
            agent.search._cache.clear()
            t = time.perf_counter()
            found = await agent._with_found_tools(ctx)
            agent.search._cache.clear()
            lat.append((time.perf_counter() - t) * 1000)
            block.append(tokens(found.items[-1].text_content) - tokens(q["q"]))
        out["block_tokens_mean"] = round(statistics.mean(block))
        out["search_ms_p50"] = round(statistics.median(lat), 2)
        out["search_ms_max"] = round(max(lat), 2)
    return out


async def main() -> None:
    onnx = sys.argv[1] if len(sys.argv) > 1 else None  # an ONNX encoder folder: hybrid
    off, on = await measure(False), await measure(True, onnx)
    per_turn_off = off["schema_tokens"] + off["instruction_tokens"]
    per_turn_on = on["schema_tokens"] + on["instruction_tokens"] + on["block_tokens_mean"]
    print("off:", off)
    print("on: ", on)
    print(
        f"per turn (schemas + instructions + found tools): {per_turn_off} → {per_turn_on} "
        f"tokens ({100 * (1 - per_turn_on / per_turn_off):.0f}% less)"
    )


if __name__ == "__main__":
    asyncio.run(main())
