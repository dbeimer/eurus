"""`settings`: find, read and change Eurus's settings by voice.

With the session's `AgentConfig` (config/remote.py) every published setting is reachable; the
voice switches that are not editable there (`tool_scripts.enabled`) stay on
application/settings_registry.py, which is also all there is without a worker (`config=None`).
"""

import json
import unicodedata
from typing import Any

from livekit.agents import RunContext

from eurus.application import settings_registry as registry
from eurus.config import schema
from eurus.config.remote import _section_of
from eurus.tools.recall_tool import offload

SHOWN = 15
# Changed only after an explicit yes: `files.roots` widens what Eurus may read; no credential
# is editable today, the words guard the ones a later schema might publish.
SECRET_WORDS = {"key", "token", "secret", "password", "credential", "credentials"}


def plain(text: str) -> str:
    text = unicodedata.normalize("NFD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def sensitive(key: str) -> bool:
    return key == "files.roots" or bool(SECRET_WORDS & set(key.replace(".", "_").split("_")))


def _by_registry(key: str) -> bool:
    return key in registry.SWITCHES and key not in schema.BY_PATH


def _snapshot(config) -> tuple[dict[str, dict], dict[str, Any], list[str]]:
    """Every published field by path, the current values and the paths waiting for a restart."""
    # ponytail: walks the RPC pages (three file reads); a direct read if voice use makes it slow
    fields, values, offset = {}, {}, 0
    while offset is not None:
        page = config.get(offset)
        fields.update({f["path"]: f for f in page["schema"]})
        values.update(page["values"])
        offset = page["next"]
    return fields, values, page["pendingRestart"]


def _restart(config, f: dict) -> bool:
    return f["apply"] != "live" or _section_of(f["path"]) not in config.appliers


def _readonly(f: dict) -> bool:
    return f["readonly"] and not _by_registry(f["path"])


def convert(f: dict, text: str) -> Any:
    """The spoken `text` as the field's type, or ValueError."""
    kind, text = f["type"], text.strip()
    if kind == "boolean":
        if text.lower() not in registry.TRUE | registry.FALSE:
            raise ValueError("true o false")
        return text.lower() in registry.TRUE
    if kind == "integer":
        return int(text)
    if kind == "number":
        number = float(text)
        return int(number) if number.is_integer() and "." not in text else number
    if kind == "list":
        if text.startswith("["):
            return json.loads(text)
        return [part.strip() for part in text.split(",") if part.strip()]
    return text


def _list(config, key: str) -> dict:
    if config is None:
        rows = registry.listing()
        if key:
            rows = [r for r in rows if _matches(key, r["key"], r["description"])]
        return {"ok": True, "settings": rows}
    fields, values, _ = _snapshot(config)
    if not key:
        sections: dict[str, int] = {}
        for f in fields.values():
            sections[f["section"]] = sections.get(f["section"], 0) + 1
        return {"ok": True, "sections": sections, "hint": "list with a word in `key` to search"}
    found = [f for f in fields.values() if _matches(key, f["path"], f["section"], f["description"])]
    rows = [
        {
            "key": f["path"],
            "description": f["description"],
            "value": _value(values, f["path"]),
            **({"readonly": True} if _readonly(f) else {}),
        }
        for f in found[:SHOWN]
    ]
    return {"ok": True, "settings": rows, **({"more": len(found) - SHOWN} if found[SHOWN:] else {})}


def _value(values: dict, key: str) -> Any:
    return registry.current(key) if _by_registry(key) else values.get(key)


def _matches(query: str, *texts: str) -> bool:
    hay = plain(" ".join(texts))
    return all(word in hay for word in plain(query).split())


def _get(config, key: str) -> dict:
    fields, values, pending = _snapshot(config)
    f = fields.get(key)
    if f is None:
        return _unknown()
    return {
        "ok": True,
        "key": key,
        "value": values.get(key),
        "description": f["description"],
        **{k: f[k] for k in ("type", "choices", "min", "max") if k in f},
        "readonly": f["readonly"],
        "needs_restart": _restart(config, f),
        "restart_pending": key in pending,
    }


def _unknown() -> dict:
    return {"ok": False, "code": "unknown_setting", "hint": "list with a word in `key` to search"}


def _set(config, key: str, value: str | None, confirmed: bool) -> dict:
    """`value=None` resets the setting to config.yaml's."""
    fields, values, _ = _snapshot(config)
    f = fields.get(key)
    if f is None:
        return _unknown()
    if f["readonly"]:
        return {"ok": False, "code": "read_only", "key": key}
    new = None
    if value is not None:
        try:
            new = convert(f, value)
        except ValueError:
            accepts = f.get("choices") or f["type"]
            return {"ok": False, "code": "invalid_value", "key": key, "accepts": accepts}
    if sensitive(key) and not confirmed:
        return {
            "ok": False,
            "code": "needs_confirmation",
            "key": key,
            "current": values.get(key),
            "new": new,
            "detail": "ask the user; call again with confirmed=true only after an explicit yes",
        }
    reply = config.set({key: new})
    if not reply["ok"]:
        code = "invalid_value" if reply["error"] == "invalid" else reply["error"]
        return {"ok": False, "code": code, "key": key, "detail": reply.get("message", "")}
    if value is None:
        new = _snapshot(config)[1].get(key)
    if key in registry.SWITCHES:  # the «Agente» tab and `settings.json` readers follow
        registry.SWITCHES[key].value = new
        for listener in registry.listeners:
            listener(key, new)
    applied = key in reply["applied"]
    return {
        "ok": True,
        "key": key,
        "old": values.get(key),
        "new": new,
        "applied": applied,
        "needs_restart": not applied,
    }


async def settings(
    context: RunContext,
    action: str,
    key: str = "",
    value: str = "",
    confirmed: bool = False,
    config=None,
) -> str:
    """The tool's answer as JSON: `{"ok": true, ...}` or `{"ok": false, "code": ...}`."""
    key = key.strip()
    use_registry = config is None or _by_registry(key)
    if action == "list":
        out = _list(config, key)
    elif action not in ("get", "set", "reset"):
        out = {"ok": False, "code": "invalid_value", "detail": "usa list, get, set o reset"}
    elif not key:
        out = {"ok": False, "code": "invalid_value", "detail": "falta `key`"}
    elif use_registry and key not in registry.SWITCHES:
        out = {"ok": False, "code": "unknown_setting", "available": sorted(registry.SWITCHES)}
    elif use_registry and action == "get":
        out = {"ok": True, "key": key, "value": registry.current(key)}
    elif use_registry and action == "set":
        out = await registry.set(key, value)
    elif use_registry:
        out = {"ok": False, "code": "invalid_value", "detail": "este ajuste no admite reset"}
    elif action == "get":
        out = _get(config, key)
    else:
        out = _set(config, key, value if action == "set" else None, confirmed)
    # ponytail: 15 short rows are the answer the model asked for, so the cut sits above them
    return offload(json.dumps(out, ensure_ascii=False), limit=2500)
