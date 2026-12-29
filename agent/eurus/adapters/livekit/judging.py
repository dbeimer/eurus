"""The judge and the command checks, shared by the flow engine and the tasks: a model weighs
criteria against an output and the files it cites; a command says it with its exit code."""

from __future__ import annotations

import shlex
import sys
from collections.abc import AsyncIterator, Callable
from typing import Any

from livekit.agents import ChatContext
from loguru import logger

from eurus.application import flows as F

# LiveKit's job processes ignore SIGTERM and SIGINT, and an ignored signal survives `exec`: this
# restores them and becomes the shell. Not `preexec_fn`, which can deadlock a process with
# threads. SIGPIPE and SIGXFSZ, because Python ignores them when it starts.
_CLEAN_SHELL = (
    "import os, signal, sys\n"
    "for name in ('SIGTERM', 'SIGINT', 'SIGPIPE', 'SIGXFSZ'):\n"
    "    signal.signal(getattr(signal, name), signal.SIG_DFL)\n"
    "os.execl('/bin/sh', 'sh', '-c', sys.argv[1])"
)


async def run_commands(
    commands, cwd: str | None, timeout: float, wrap: Callable[[str], str] | None = None
) -> AsyncIterator[tuple[str, int | None, str]]:
    """`(command, exit code, output)` of each, one at a time; a shell that cannot run is a
    failed command, never an exception. `wrap` confines what actually runs.
    They run as if launched by hand: without Eurus's `.env` nor its ignored signals."""
    from eurus.config.settings import child_env
    from eurus.tools.terminal_tool import _shell

    for command in commands:
        try:
            actual = wrap(command) if wrap else command
            clean = shlex.join([sys.executable, "-I", "-S", "-c", _CLEAN_SHELL, actual])
            code, output = await _shell(clean, timeout, cwd, child_env())
        except TimeoutError:
            code, output = -1, f"tiempo límite de {timeout} s agotado"
        except Exception as exc:
            code, output = -1, f"no se pudo ejecutar: {exc}"
        yield command, code, output


async def verdict(
    *,
    spec: dict | None,
    llm_for: Callable,
    complete: Callable,
    voice_llm: Callable[[], Any] | None,
    prompt: str,
    criteria: int,
    evidence: str = "",
    label: str = "",
) -> tuple[F.Verdict, str | None]:
    """`(verdict, raw reply)`. A judge that fails or cannot be read approves nothing."""
    ctx = ChatContext.empty()
    ctx.add_message(role="system", content=F.JUDGE_SYSTEM_PROMPT)
    if evidence:
        prompt += "\n\nFiles cited by the agent, read from disk by the workflow:\n" + evidence
    ctx.add_message(role="user", content=prompt)
    try:
        model = await llm_for(spec["provider"], spec["model"]) if spec else None
        raw = await complete(model or voice_llm(), ctx)
    except Exception:
        logger.exception("judge failed | {}", label)
        return F.Verdict("continue", "el juez falló", failed=True), None
    return F.parse_verdict(raw, criteria), raw
