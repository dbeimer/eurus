"""Shell commands read by whoever decides if they may run: Eurus, for its own and for the code
agents' permissions, and the ACP host."""

from __future__ import annotations

import re
import shlex

GIT = r"\bgit(?:\s+(?:-[Cc]\s+\S+|-\S+))*\s+"
_ARGS = r"[^;&|\n]*"
RESERVED_COMMAND = re.compile(
    rf"{GIT}push\b|\brm\b{_ARGS}\s-(\w*[rR]|-recursive)"
    rf"|{GIT}(checkout|switch|clean|restore|stash\s+(drop|clear))\b"
    rf"|{GIT}reset\b{_ARGS}\s--hard\b"
    rf"|{GIT}branch\b{_ARGS}(\s-\w*D|\s--delete\b{_ARGS}\s(--force|-f)\b"
    rf"|\s(--force|-f)\b{_ARGS}\s--delete\b)"
)
_HARMLESS_REDIRECTION = re.compile(r"(?<!\S)\d?>\s?(&\d|/dev/null)(?!\S)")
_NESTED = re.compile(r"`|\$\(|!(?=[!\w?$-])")
_KEYSTROKES = re.compile(r"[\x00-\x09\x0b-\x1f\x7f]")
_CHAINS = {";", "|", "&&", "||"}


def segments(command: str) -> list[str] | None:
    """The commands of a chain, unquoted; None when something in it could hide another one."""
    command = _HARMLESS_REDIRECTION.sub(" ", command).replace("\n", " ; ")
    if _NESTED.search(command) or _KEYSTROKES.search(command):
        return None
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split, lexer.commenters = True, ""
    parts: list[list[str]] = [[]]
    try:
        for token in lexer:
            if token in _CHAINS:
                parts.append([])
            elif set(token) <= set("();<>|&"):
                return None
            else:
                parts[-1].append(token)
    except ValueError:
        return None
    return [" ".join(words) for words in parts if words]


def trusted(command: str, patterns: list[str]) -> bool:
    """Every chained segment of `command` matches a trusted pattern; no patterns, never."""
    parts = segments(command)
    return bool(parts) and all(any(re.match(p, part) for p in patterns) for part in parts)
