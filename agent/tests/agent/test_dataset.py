import json

from livekit.agents import function_tool, llm

from eurus.agent import dataset


@function_tool
async def get_time() -> str:
    """Current time."""
    return "12:00"


def test_record_roundtrip():
    tmp_path = dataset.DIR  # tests/conftest.py points it at tmp_path
    ctx = llm.ChatContext()
    ctx.add_message(role="system", content="Eres Eurus.")
    ctx.add_message(role="user", content="¿Qué hora es?")
    call = llm.FunctionToolCall(name="get_time", arguments="{}", call_id="c1")
    dataset.record(ctx, [get_time], "Un momento.", [call])
    dataset.record(ctx, [get_time], "Son las 12.", [], interrupted=True)

    (day,) = tmp_path.glob("*.jsonl")
    assert len(list((tmp_path / "prompts").iterdir())) == 1  # system prompt stored once
    first, second = dataset.load(day)
    assert [m["role"] for m in first["messages"]] == ["system", "user", "assistant"]
    assert first["messages"][0]["content"] == "Eres Eurus."
    assert first["messages"][-1]["tool_calls"][0]["function"]["name"] == "get_time"
    assert first["tools"][0]["function"]["name"] == "get_time"
    assert second["interrupted"] and second["messages"][-1]["content"] == "Son las 12."
    assert json.loads(day.read_text().splitlines()[0])["system"] == first["system"]
