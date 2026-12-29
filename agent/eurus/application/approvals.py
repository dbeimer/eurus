"""Which MCP calls act for the user (docs/mcp.md, «Aprobación antes de actuar»)."""

from __future__ import annotations

import json
import re

POLICIES = ("auto", "always", "never")
VERB_ARGUMENTS = ("action", "operation", "method")

READS = frozenset(
    "get list read search find fetch query lookup describe check count view show".split()
)
ACTS = frozenset(
    "send reply forward post publish share invite respond rsvp accept decline pay buy purchase "
    "order book transfer push merge cancel delete remove trash".split()
)
CHANGES_IF_SHARED = frozenset(
    "create add insert update edit modify patch write move schedule".split()
)
SHARED_THINGS = frozenset(
    "event meeting appointment calendar invitation message email mail issue pull comment review "
    "release".split()
)
FILES = frozenset("file files directory folder".split())
VERBS = READS | ACTS | CHANGES_IF_SHARED
CARD_BYTES = 12_000


def _words(name: str) -> list[str]:
    return re.findall(r"[a-z]+", re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower())


def _verb(words: list[str]) -> str | None:
    return next((w for w in words if w in VERBS), None)


def writes_files(tool: str) -> bool:
    words = _words(tool)
    return _verb(words) in ACTS | CHANGES_IF_SHARED and not FILES.isdisjoint(words)


def _acts(tool: str, action: str = "") -> bool:
    words = _words(action) + _words(tool)
    verb = _verb(words)
    if verb in CHANGES_IF_SHARED:
        return any(w.removesuffix("s") in SHARED_THINGS for w in words)
    return verb in ACTS


def acts(tool: str, arguments: dict) -> bool:
    return _acts(tool, " ".join(str(arguments[k]) for k in VERB_ARGUMENTS if k in arguments))


def may_act(tool: str, parameters: dict) -> bool:
    properties = parameters.get("properties") or {}
    actions = [properties[k] for k in VERB_ARGUMENTS if isinstance(properties.get(k), dict)]
    if any("enum" not in a for a in actions):
        return True
    return _acts(tool) or any(_acts(tool, str(v)) for a in actions for v in a["enum"])


def detail(arguments: dict) -> str:
    lines = [
        f"{k}: {v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)}"
        for k, v in arguments.items()
    ]
    raw = "\n".join(lines).encode()
    if len(raw) <= CARD_BYTES:
        return raw.decode()
    return raw[:CARD_BYTES].decode(errors="ignore") + "\n… (recortado: hay más de lo que ves)"
