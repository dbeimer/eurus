from __future__ import annotations

EFFORTS = ("none", "low", "medium", "high", "xhigh", "max")
VERBOSITIES = ("low", "medium", "high")

_OFF = {
    "haiku": "disabled",
    "claude-haiku-5-5": "disabled",
    "claude-haiku-4-5": "disabled",
    "claude-haiku-4-5-20251001": "disabled",
    "claude-sonnet-5-5": "between_tools",
    "claude-sonnet-5": "disabled",
    "claude-opus-4-8": "disabled",
    "claude-opus-4-7": "disabled",
    "gpt-6-luna": "disabled",
    "gpt-5-6-luna": "disabled",
    "gpt-5-6-terra": "disabled",
}


def thinking_off(model: str | None) -> str | None:
    return _OFF.get((model or "").rsplit("/", 1)[-1].replace(".", "-"))


def resolve(model: str | None, effort: str | None) -> str:
    if effort in (None, "none"):
        return "none" if thinking_off(model) else "low"
    return effort
