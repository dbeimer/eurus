import pytest
from loguru import logger

from eurus.adapters.observability.logging import record_event
from eurus.application.events import RuntimeEvent


@pytest.mark.asyncio
async def test_code_agent_events_are_logged_without_agent_text_or_full_paths():
    lines = []
    handle = logger.add(lambda message: lines.append(str(message)), level="INFO")
    try:
        await record_event(
            RuntimeEvent(
                "CODE_AGENT_TURN_DONE",
                {"response": "SENTINEL-RESPONSE", "locations": ["/Users/x/secret/file.py"]},
                "s",
                0,
            )
        )
        await record_event(RuntimeEvent("TOOL_RESULT", {"result": "plain"}, "s", 0))
    finally:
        logger.remove(handle)
    assert "SENTINEL-RESPONSE" not in lines[0] and "/Users/x/secret" not in lines[0]
    assert "file.py" in lines[0] and "17 chars" in lines[0]
    assert "plain" in lines[1]
