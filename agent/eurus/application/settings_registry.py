"""Voice switches: the options the `settings` tool may list, read and change (voice-settings).

Stdlib only. `SWITCHES` is the static table (key, description, kind): `load_settings` validates
the saved overlay against it before any session exists. A host then `bind`s each switch to its
live value and an `apply` that changes it without a restart; `set` validates, applies and saves.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from eurus.config import paths

logger = logging.getLogger(__name__)

TRUE, FALSE = {"true", "yes", "on", "sí", "si"}, {"false", "no", "off"}


@dataclass
class Switch:
    key: str  # the config.yaml key, dotted
    description: str
    kind: str = "bool"  # "bool", "int" or "choice"
    choices: tuple = ()
    value: Any = None  # effective value; set by `bind`
    apply: Callable[[Any], Awaitable[None]] | None = field(default=None, repr=False)


SWITCHES: dict[str, Switch] = {
    s.key: s
    for s in (
        Switch(
            "tool_scripts.enabled",
            "Modo código: Eurus escribe scripts que llaman a sus tools (script_run)",
        ),
        Switch(
            "code_agents.auto_reply",
            "Eurus responde sola a las preguntas de los agentes de código",
        ),
        Switch("reading.auto_resume", "La lectura en voz alta se reanuda sola tras una pausa"),
    )
}


def coerce(switch: Switch, value: Any) -> Any:
    """`value` as the switch's type, or ValueError."""
    if switch.kind == "bool":
        if isinstance(value, str) and value.strip().lower() in TRUE | FALSE:
            return value.strip().lower() in TRUE
        if type(value) is bool:
            return value
    elif switch.kind == "int":
        if isinstance(value, str) and value.strip().lstrip("-").isdigit():
            value = int(value)
        if type(value) is int:
            return value
    elif value in switch.choices:
        return value
    raise ValueError(switch.key)


def read(path=None) -> dict[str, Any]:
    """The saved overlay, `{}` when absent. A broken file is a configuration error upstream."""
    path = path or paths.SETTINGS_OVERLAY_PATH
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("settings.json: se requiere un objeto")
    return data


# Called with `(key, new)` after every successful `set`, by voice or by RPC («Agente» tab).
listeners: list[Callable[[str, Any], None]] = []


def bind(key: str, value: Any, apply: Callable[[Any], Awaitable[None]] | None = None) -> None:
    """Attach the live value and the hot `apply` of a switch (host, at session start)."""
    switch = SWITCHES[key]
    switch.value, switch.apply = value, apply


def on_apply(key: str, apply: Callable[[Any], Awaitable[None]]) -> None:
    """Attach only the hot `apply`, for a host that owns the component the value lives in."""
    SWITCHES[key].apply = apply


def current(key: str) -> Any:
    return SWITCHES[key].value


def _kinds(switch: Switch) -> str:
    return "true/false" if switch.kind == "bool" else str(switch.choices or "entero")


def listing() -> list[dict]:
    try:
        saved = read()
    except (OSError, ValueError):
        saved = {}
    return [
        {
            "key": s.key,
            "description": s.description,
            "type": _kinds(s),
            "kind": s.kind,
            "choices": list(s.choices),
            "value": s.value,
            "source": "voz" if s.key in saved else "yaml",
        }
        for s in SWITCHES.values()
    ]


async def set(key: str, value: Any) -> dict:  # noqa: A001 - the spec's name
    """Validate, apply in the running session and persist. A dict with `ok` and a `code`."""
    switch = SWITCHES.get(key)
    if switch is None:
        return {"ok": False, "code": "unknown_setting", "available": sorted(SWITCHES)}
    try:
        new = coerce(switch, value)
    except ValueError:
        return {"ok": False, "code": "invalid_value", "key": key, "accepts": _kinds(switch)}
    old = switch.value
    if switch.apply is not None:
        await switch.apply(new)
    switch.value = new
    try:
        data = read()
    except ValueError:  # an unreadable file is replaced: the new value is what counts
        data = {}
    data[key] = new
    paths.SETTINGS_OVERLAY_PATH.parent.mkdir(parents=True, exist_ok=True)
    paths.SETTINGS_OVERLAY_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
    for listener in listeners:
        listener(key, new)
    return {"ok": True, "key": key, "old": old, "new": new}
