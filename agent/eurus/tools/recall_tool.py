"""Large tool results stay out of the chat history: a preview plus a ref goes to the LLM, the
full text waits here until `recall` is called."""

from itertools import count

from livekit.agents import RunContext

from eurus.adapters.observability.logging import logger

PREVIEW = 300
LIMIT = 1200
# A tool's own data the model acts on (a window's elements, a client reply): whole up to here,
# else the first part. 1200 left cua-driver's get_window_state as a 300-char preview: the model
# saw the screenshot but never the element tokens and read the window again and again.
TOOL_LIMIT = 4000
TOOL_PREVIEW = 1500
RECALL_CAP = TOOL_LIMIT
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
    part = "the end" if tail else "the start"
    note = (
        f"[ref {ref}: this is {part} of {len(text)} chars; the full text is recall('{ref}') "
        "(a pattern or line range narrows it). Read it when you need what is missing.]"
    )
    if tail:
        return f"{note}\n…{text[-preview:]}"
    return f"{text[:preview]}\n{note}"


def refer(text: str) -> str:
    """The ref of a text the history keeps only as a line; the same text keeps its ref."""
    ref = next((r for r, full in _store.items() if full == text), None)
    if ref is None:
        ref = f"h{next(_ids)}"
        _store[ref] = text
    return ref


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
    offset: int = 0,
) -> str:
    """
    Read back a stored tool result by its ref. Narrow with a case-insensitive `pattern`
    (only matching lines) or a 1-based line range. A long answer is cut and says the
    `offset` that continues it.

    Args:
        ref: The ref shown in the preview or the index, e.g. "r3" or "h12".
        pattern: Substring to filter lines by (case-insensitive).
        start_line: First line to include (1-based).
        end_line: Last line to include (inclusive).
        offset: Character to start from, as the cut note says.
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
    whole = "\n".join(lines)
    out = whole[offset : offset + RECALL_CAP]
    if offset + RECALL_CAP < len(whole):  # one long line (an MCP JSON reply) has no lines
        end = offset + RECALL_CAP
        out += f"\n[...cut at {end} of {len(whole)} chars; recall with offset={end} goes on]"
    return out or "(no matching lines)"
