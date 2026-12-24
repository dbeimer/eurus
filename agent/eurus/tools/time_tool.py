from datetime import datetime

from livekit.agents import RunContext

from eurus.adapters.observability.logging import logger
from eurus.application import event_types as ET
from eurus.application.events import emit


async def get_time(context: RunContext) -> str:
    """Get the current date and time."""
    await emit(ET.TOOL_CALLED, {"tool": "get_time"})
    result = datetime.now().astimezone().strftime("%A %B %d, %H:%M %Z (UTC%z)")
    await emit(ET.TOOL_RESULT, {"tool": "get_time", "result": result})
    logger.debug("get_time | {}", result)
    return result
