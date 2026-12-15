import pytest

from eurus.tools import recall_tool
from eurus.tools.recall_tool import offload, recall


@pytest.fixture(autouse=True)
def fresh_store():
    recall_tool.clear()


def test_short_text_passes_through():
    assert offload("hola", limit=10) == "hola"


@pytest.mark.asyncio
async def test_long_text_is_previewed_and_recoverable():
    text = "\n".join(f"line {i} {'alpha' if i % 2 else 'beta'}" for i in range(1, 201))
    out = offload(text, preview=40, limit=100)
    assert out.startswith(text[:40]) and "[ref r1:" in out and len(out) < 250
    assert await recall(None, "r1", "alpha", 1, 4) == "line 1 alpha\nline 3 alpha"
    assert await recall(None, "r1", None, 199, None) == "line 199 alpha\nline 200 beta"
    assert "capped" in await recall(None, "r1")
    assert (await recall(None, "nope")).startswith("Unknown ref")
