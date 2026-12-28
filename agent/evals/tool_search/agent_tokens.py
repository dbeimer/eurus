"""What the model receives every turn, with tool search off and on, in the real agent.

    uv run python evals/tool_search/agent_tokens.py [--no-mcp]

The agent's own tools are the real ones (with the user's tools_off); client tools come from
the catalog and, unless --no-mcp, 59 synthetic MCP tools as distractors. The model is the
default one (tool_search.embeddings). Tokens are characters / 4 (the same proxy as bench.py)."""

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
from livekit.agents import function_tool  # noqa: E402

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
    """2.77 characters a token: Anthropic's own count on ten real Eurus requests (±1%)."""
    return round(len(text) / 2.77)


async def measure(enabled: bool, mcp: bool) -> dict:
    from eurus.adapters import embeddings
    from eurus.config.paths import PROJECT_DIR

    options = tool_search_options({"enabled": enabled})
    factory = embeddings.factory(options, PROJECT_DIR)
    agent = EurusVoiceAgent(tool_search=options, embedder_factory=factory)
    catalog = json.loads((HERE / "catalog_eurus.json").read_text())
    agent.client_tools = [raw_tool(t) for t in catalog if t.get("origin") == "client"]
    agent.mcp_tools = [raw_tool(t) for t in catalog_mcp.tools()] if mcp else []
    await agent.rebuild()
    if enabled:
        t = time.perf_counter()
        await agent.search._dense
        await agent._ready_task  # republished with the core tools
        print(f"index ready in {time.perf_counter() - t:.1f} s")
    schemas = json.dumps([schema_of(t) for t in agent.tools], ensure_ascii=False)
    out = {
        "published_tools": len(agent.tools),
        "schema_tokens": tokens(schemas),
        "instruction_tokens": tokens(agent.instructions),
    }
    if enabled:
        lat, block = [], []
        for q in Q.queries():
            agent.search._cache.clear()
            t = time.perf_counter()
            found = await agent.tool_find(None, q["q"])  # what a search the model makes costs
            lat.append((time.perf_counter() - t) * 1000)
            block.append(tokens(found))
        out["tool_find_tokens_mean"] = round(statistics.mean(block))
        out["search_ms_p50"] = round(statistics.median(lat), 2)
        out["search_ms_max"] = round(max(lat), 2)
    return out


async def main() -> None:
    mcp = "--no-mcp" not in sys.argv
    off, on = await measure(False, mcp), await measure(True, mcp)
    per_turn_off = off["schema_tokens"] + off["instruction_tokens"]
    per_turn_on = on["schema_tokens"] + on["instruction_tokens"]
    print("off:", off)
    print("on: ", on)
    print(
        f"per turn (schemas + instructions): {per_turn_off} → {per_turn_on} tokens "
        f"({100 * (1 - per_turn_on / per_turn_off):.0f}% less); a turn that searches adds "
        f"~{on['tool_find_tokens_mean']} tokens and one more model call"
    )


if __name__ == "__main__":
    asyncio.run(main())
