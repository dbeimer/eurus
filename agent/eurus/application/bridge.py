"""Voice bridge helpers: who a turn is for, and how an agent reply sounds when read aloud."""

from __future__ import annotations

import difflib
import re

_WORD = re.compile(r"\w+")
LEAD_WORDS = 3  # "Ok, Eurus vuelve": the name may follow a filler word or two
_CODE_BLOCK = re.compile(r"```.*?```", re.S)
_REF = re.compile(r"\[ref r\d+:.*?\]", re.S)
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_INLINE = re.compile(r"`([^`]*)`")
_MARKS = re.compile(r"^\s{0,3}#{1,6}\s*|^\s*[-*+]\s+|^\s*>\s?|[*_~]{1,3}", re.M)


def addressed_to_assistant(
    text: str,
    name: str,
    aliases: tuple[str, ...] | list[str] = (),
    threshold: float = 0.8,
    tail_words: int = 0,
) -> str | None:
    """The turn after the assistant's name, or None when it is not for the assistant.

    Each of the first `LEAD_WORDS` words is compared, lowercased, with the name and its
    aliases: exact match or a `difflib` ratio at or above `threshold` (STT variants like
    "Euros"). "Eurus." alone is returned as is so the model still gets something to answer.
    `tail_words` also checks the last words (a closing vocative: "¿me oyes, Eurus?") and
    returns the text before the name; the bridge keeps the default 0.
    """
    names = [name.lower(), *(alias.lower() for alias in aliases)]

    def is_name(match: re.Match) -> bool:
        word = match.group().lower()
        return word in names or (
            max(difflib.SequenceMatcher(None, word, n).ratio() for n in names) >= threshold
        )

    words = list(_WORD.finditer(text))
    for match in words[:LEAD_WORDS]:
        if is_name(match):
            return text[match.end() :].lstrip(" ,.:;!?¡¿-") or text.strip()
    for match in words[LEAD_WORDS:][-tail_words:] if tail_words else ():
        if is_name(match):
            return text[: match.start()].rstrip(" ,.:;!?¡¿-") or text.strip()
    return None


def strip_for_speech(text: str) -> str:
    """Drop code blocks, inline code, markdown marks, links and stored-ref tails; collapse space."""
    text = _CODE_BLOCK.sub(" ", text)
    text = _REF.sub(" ", text)
    text = _LINK.sub(r"\1", text)
    text = _INLINE.sub(r"\1", text)
    text = _MARKS.sub("", text)
    return re.sub(r"\s+", " ", text).strip()
