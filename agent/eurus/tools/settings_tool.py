"""`settings`: list, read and change the voice switches (application/settings_registry.py)."""

import json

from livekit.agents import RunContext

from eurus.application import settings_registry as registry


async def settings(context: RunContext, action: str, key: str = "", value: str = "") -> str:
    """The tool's answer as JSON: `{"ok": true, ...}` or `{"ok": false, "code": ...}`."""
    if action == "list":
        out = {"ok": True, "settings": registry.listing()}
    elif action in ("get", "set") and not key:
        out = {"ok": False, "code": "invalid_value", "detail": "falta `key`"}
    elif action == "get":
        if key in registry.SWITCHES:
            out = {"ok": True, "key": key, "value": registry.current(key)}
        else:
            out = {"ok": False, "code": "unknown_setting", "available": sorted(registry.SWITCHES)}
    elif action == "set":
        out = await registry.set(key, value)
    else:
        out = {"ok": False, "code": "invalid_value", "detail": "usa list, get o set"}
    return json.dumps(out, ensure_ascii=False)
