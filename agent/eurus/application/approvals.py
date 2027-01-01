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
# Words of an argument that says who or what it reaches: never content the model may choose.
DESTINATIONS = frozenset(
    "to cc bcc recipient recipients attendee attendees guest guests invitee invitees channel "
    "channels chat thread user users username owner org organization repo repository project team "
    "group calendar account phone number address addresses email emails url uri webhook assignee "
    "assignees reviewer reviewers visibility id ids path folder target destination".split()
)
VERBS = READS | ACTS | CHANGES_IF_SHARED
CARD_BYTES = 12_000


def _words(name: str) -> list[str]:
    return re.findall(r"[a-z]+", re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower())


def _acts(tool: str, action: str = "") -> bool:
    words = _words(action) + _words(tool)
    verb = next((w for w in words if w in VERBS), None)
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


def free_arguments(names: list[str]) -> list[str]:
    """The ones that are content, without those that say where it goes."""
    return [n for n in names if not DESTINATIONS & set(_words(n))]


def fits(grant: dict, arguments: dict) -> bool:
    """Whether a call goes exactly where the user's own words said (a routine's `grants`)."""
    fixed = grant["fixed"]
    given = {k for k, v in arguments.items() if v not in (None, "", [], {})}
    return (
        bool(fixed.keys() - set(VERB_ARGUMENTS))
        and given <= fixed.keys() | set(grant["free"])
        and all(_several(arguments.get(k)) == _several(v) for k, v in fixed.items())
    )


def _several(value) -> list:
    return value if isinstance(value, list) else [value]


def detail(arguments: dict) -> str:
    lines = [
        f"{k}: {v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)}"
        for k, v in arguments.items()
    ]
    raw = "\n".join(lines).encode()
    if len(raw) <= CARD_BYTES:
        return raw.decode()
    return raw[:CARD_BYTES].decode(errors="ignore") + "\n… (recortado: hay más de lo que ves)"
