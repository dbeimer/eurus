import sys
from os import PathLike
from pathlib import Path, PurePath

from loguru import logger

_configured = False


def setup_logger(
    level: str = "DEBUG",
    log_file: str | PathLike[str] = "storage/logs/eurus.log",
):
    global _configured
    if _configured:
        return logger

    logger.remove()

    logger.add(
        sys.stderr,
        level=level,
        format=(
            "<green>{time:HH:mm:ss.SSS}</green> | "
            "<level>{level: <8}</level> | "
            "<cyan>{name}</cyan>:<cyan>{line}</cyan> | "
            "<level>{message}</level>"
        ),
        colorize=True,
    )

    log_path = Path(log_file)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logger.add(
        log_path,
        level="DEBUG",
        serialize=True,
        rotation="10 MB",
        retention="7 days",
    )

    _configured = True
    return logger


_SENSITIVE = {"response", "rawInput", "raw_input", "content", "report"}


def _redact(value):
    """Code-agent payloads carry agent prose, tool inputs and paths; log only their shape."""
    if isinstance(value, dict):
        return {
            key: f"<{len(str(item))} chars>" if key in _SENSITIVE else _redact(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact(item) for item in value]
    if isinstance(value, str) and "/" in value:
        return PurePath(value).name
    return value


async def record_event(event):
    """Optional bounded telemetry sink; never required to update conversation state."""
    payload = _redact(event.payload) if event.type.startswith("CODE_AGENT_") else event.payload
    logger.info(
        "Event | session={} conversation={} type={} payload={}",
        event.session_id,
        event.conversation_id,
        event.type,
        payload,
    )
