"""Large tool results stay out of the chat history: a preview plus a ref goes to the LLM, the
full text waits here until `recall` is called."""

from itertools import count

from livekit.agents import RunContext

from eurus.adapters.observability.logging import logger

PREVIEW = 300
LIMIT = 1200
RECALL_CAP = 1500
# ponytail: process-wide dict; LiveKit runs one job per process and the console is one session.
# Move into SessionRuntime if a process ever hosts several conversations.
_store: dict[str, str] = {}
_ids = count(1)


def offload(text: str, *, preview: int = PREVIEW, limit: int = LIMIT, tail: bool = False) -> str:
    """Return `text` unchanged when short; otherwise store it and return a preview with a ref.
    `tail` previews the end instead, for texts whose conclusion comes last."""
    if len(text) <= limit:
        return text
    ref = f"r{next(_ids)}"
    _store[ref] = text
    logger.debug("offload | ref={} chars={}", ref, len(text))
    note = (
        f"[ref {ref}: {len(text)} chars stored. Call recall('{ref}') only if "
        "the user asks for details; a pattern or line range narrows it.]"
    )
    if tail:
        return f"{note}\n…{text[-preview:]}"
    return f"{text[:preview]}\n{note}"


def restore(text: str) -> str:
    """The full text behind an `offload` preview, or `text` itself when it isn't one. For
    wrappers that need the whole result to bound it their own way."""
    for ref, full in _store.items():
        if f"[ref {ref}: " in text:
            return full
    return text


def clear() -> None:
    global _ids
    _store.clear()
    _ids = count(1)


async def recall(
    context: RunContext,
    ref: str,
    pattern: str | None = None,
    start_line: int | None = None,
    end_line: int | None = None,
) -> str:
    """
    Read back a stored tool result by its ref. Narrow with a case-insensitive `pattern`
    (only matching lines) or a 1-based line range. Output is capped; narrow instead of paging.

    Args:
        ref: The ref shown in the preview, e.g. "r3".
        pattern: Substring to filter lines by (case-insensitive).
        start_line: First line to include (1-based).
        end_line: Last line to include (inclusive).
    """
    text = _store.get(ref)
    if text is None:
        return f"Unknown ref '{ref}'. Known: {', '.join(_store) or 'none'}."
    lines = text.splitlines()
    if start_line or end_line:
        lines = lines[(start_line or 1) - 1 : end_line]
    if pattern:
        needle = pattern.lower()
        lines = [line for line in lines if needle in line.lower()]
    out = "\n".join(lines)
    if len(out) > RECALL_CAP:
        out = out[:RECALL_CAP] + "\n[...capped; narrow with pattern or line range]"
    return out or "(no matching lines)"
