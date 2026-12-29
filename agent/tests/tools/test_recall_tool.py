import pytest

from eurus.tools import recall_tool
from eurus.tools.recall_tool import offload, recall, refer


@pytest.fixture(autouse=True)
def fresh_store():
    recall_tool.clear()


def test_short_text_passes_through():
    assert offload("hola", limit=10) == "hola"


@pytest.mark.asyncio
async def test_long_text_is_previewed_and_recoverable():
    text = "\n".join(f"line {i} {'alpha' if i % 2 else 'beta'}" for i in range(1, 201))
    out = offload(text, preview=40, limit=100)
    assert out.startswith(text[:40]) and "recall('r1')" in out and len(out) < 300
    assert await recall(None, "r1", "alpha", 1, 4) == "line 1 alpha\nline 3 alpha"
    assert await recall(None, "r1", None, 199, None) == "line 199 alpha\nline 200 beta"
    assert len(await recall(None, "r1")) > 1000  # whole up to the cap
    assert (await recall(None, "nope")).startswith("Unknown ref")


@pytest.mark.asyncio
async def test_one_long_line_is_read_on_with_offset():
    text = "x" * 9000  # an MCP reply: JSON on one line, no line range helps
    offload(text)
    first = await recall(None, "r1")
    assert "offset=4000" in first
    second = await recall(None, "r1", offset=4000)
    assert second.startswith("x" * 4000) and "offset=8000" in second
    assert await recall(None, "r1", offset=8000) == "x" * 1000


@pytest.mark.asyncio
async def test_index_ref_returns_the_whole_text():
    from eurus.agent.tool_search import told_line

    text = "\n".join(f"línea {i}" for i in range(900))
    line = told_line(0, "task show demo/x", text)
    ref = line.rpartition("ref ")[2]
    assert ref.startswith("h") and refer(text) == ref  # the same text keeps its ref
    out, offset = "", 0
    while True:
        part = await recall(None, ref, offset=offset)
        body, cut, _ = part.partition("\n[...cut at ")
        out += body
        if not cut:
            break
        offset += len(body)
    assert out == text
    assert await recall(None, ref, pattern="línea 899") == "línea 899"
    assert told_line(0, "x", "corto").endswith("ya dicho: corto")  # nothing to go and fetch
