"""Write protection of a task session: its agent process runs under macOS `sandbox-exec`, so
everything it launches inherits the rules, whatever the agent's permission mode.

It stops mistakes and disobedience, not a deliberately hostile agent.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

SANDBOX_EXEC = "/usr/bin/sandbox-exec"
# The task's state file: only Eurus writes it, so the agent cannot approve its own work.
STATE_NAME = "estado.json"


class ConfineError(Exception):
    """`task_confine_unavailable`: a task session is never opened unprotected."""


def _real(path: str) -> str:
    return os.path.realpath(os.path.expanduser(path))


def _quote(path: str) -> str:
    return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _under(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/")


def rules(deny: list[str], allow: list[str]) -> str:
    """The sandbox profile; the last matching rule wins."""
    deny, allow = [_real(p) for p in deny], [_real(p) for p in allow]
    out = ["(version 1)", "(allow default)"]
    if deny:
        out.append(f"(deny file-write* {' '.join(f'(subpath {_quote(p)})' for p in deny)})")
    if allow:
        out.append(f"(allow file-write* {' '.join(f'(subpath {_quote(p)})' for p in allow)})")
        # Renaming the folder (or a parent) away would let the state file be rewritten outside.
        fixed = []
        for folder in allow:
            fixed += [f"{folder}/{STATE_NAME}", folder, *map(str, Path(folder).parents)]
        literals = " ".join(f"(literal {_quote(p)})" for p in dict.fromkeys(fixed) if p != "/")
        out.append(f"(deny file-write* {literals})")
    return "\n".join(out)


def writable(path: str, deny: list[str], allow: list[str]) -> bool | None:
    """The same rules for a write the host does itself (`fs/write_text_file`): True inside the
    allowed folders, False where protected, None elsewhere."""
    target = _real(path)
    for folder in map(_real, allow):
        if _under(target, folder):
            return target not in (folder, f"{folder}/{STATE_NAME}")
    return False if any(_under(target, _real(root)) for root in deny) else None


def available() -> bool:
    return sys.platform == "darwin" and os.access(SANDBOX_EXEC, os.X_OK)


def wrap(profile: dict, deny: list[str], allow: list[str]) -> dict:
    """`profile` with its command run under the sandbox."""
    if not available():
        raise ConfineError("task_confine_unavailable")
    command = profile.get("command")
    if not isinstance(command, str) or not command:
        raise ConfineError("task_confine_unavailable: profile has no command")
    args = ["-p", rules(deny, allow), command, *(profile.get("args") or [])]
    return {**profile, "command": SANDBOX_EXEC, "args": args}
