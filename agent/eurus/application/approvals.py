"""Which MCP calls act for the user (send a mail, create an event) and so wait for their yes.
MCP has no reliable field for it (the servers that click on the screen declare the same hints as
the ones that send mail), so the name decides; `approval` in a server's configuration overrides
it (docs/mcp.md)."""

from __future__ import annotations

import json
import re

POLICIES = ("auto", "always", "never")
# The argument that holds the verb in tools that do several things (`calendar_events`).
ACTION_KEYS = ("action", "operation", "method")

READS = frozenset(
    "get list read search find fetch query lookup describe check count view show".split()
)
ACTS = frozenset(
    "send reply forward post publish share invite respond rsvp accept decline pay buy purchase "
    "order book transfer push merge cancel delete remove trash".split()
)
# These act for the user only on what other people see too.
CHANGES = frozenset("create add insert update edit modify patch write move schedule".split())
SHARED = frozenset(
    "event meeting appointment calendar invitation message email mail issue pull comment review "
    "release".split()
)
VERBS = READS | ACTS | CHANGES
DETAIL_BYTES = 12_000  # LiveKit rejects RPC payloads over 15 KiB


def _words(name: str) -> list[str]:
    return re.findall(r"[a-z]+", re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower())


def _acts(tool: str, action: str = "") -> bool:
    words = _words(action) + _words(tool)
    verb = next((w for w in words if w in VERBS), None)
    if verb in CHANGES:
        return any(w.removesuffix("s") in SHARED for w in words)
    return verb in ACTS


def acts(tool: str, arguments: dict) -> bool:
    """This call does something in the user's name."""
    return _acts(tool, " ".join(str(arguments[k]) for k in ACTION_KEYS if k in arguments))


def may_act(tool: str, parameters: dict) -> bool:
    """Some call of this tool would: its verb may only come in the arguments."""
    properties = parameters.get("properties") or {}
    actions = [properties[k] for k in ACTION_KEYS if isinstance(properties.get(k), dict)]
    if any("enum" not in a for a in actions):
        return True
    return _acts(tool) or any(_acts(tool, str(v)) for a in actions for v in a["enum"])


def detail(arguments: dict) -> str:
    """The arguments as the user reads them on the card."""
    lines = [
        f"{k}: {v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)}"
        for k, v in arguments.items()
    ]
    raw = "\n".join(lines).encode()
    if len(raw) <= DETAIL_BYTES:
        return raw.decode()
    return raw[:DETAIL_BYTES].decode(errors="ignore") + "\n… (recortado: hay más de lo que ves)"
