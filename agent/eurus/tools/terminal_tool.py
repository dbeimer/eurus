import asyncio
import contextlib
import json
import os
import re
import signal
from pathlib import Path

from livekit.agents import RunContext

from eurus.adapters.observability.logging import logger
from eurus.application import event_types as ET
from eurus.application.events import emit
from eurus.tools.recall_tool import offload

OUTPUT_CAP = 800
# Commands Eurus left running (command_id → terminal and command): their end is announced, the
# commands the user types by hand are not. `touch` is set by the worker (queue focus).
launched: dict[str, dict] = {}
seen: set[str] = set()  # their result already reached the user (Eurus read the terminal)
touch = None
TIMEOUT = 8
# playwright-cli keeps its browser alive between calls; a cold `open` takes ~9 s.
BROWSER_TIMEOUT = 30
# Its snapshots land in the working directory: give them one of their own.
BROWSER_DIR = Path("~/.eurus/browser").expanduser()
# The user can take over the page (logins, captchas) and resume a task later: a real window
# and a profile kept on disk, whatever the model asked for.
_OPEN = re.compile(r"(playwright-cli\s+open)\b(?![^|;&]*--headed)")


def _browser_command(command: str) -> str:
    # ponytail: one profile for every task; per-task profiles if logins ever need separating
    return _OPEN.sub(rf"\1 --headed --profile={BROWSER_DIR / 'profile'}", command)


async def _shell(
    command: str, timeout: float, cwd: Path | None = None, env: dict[str, str] | None = None
) -> tuple[int | None, str]:
    # Own process group: a timeout or a cancel (a flow paused mid-command) kills `a && b`'s
    # children too, not only `sh`.
    proc = await asyncio.create_subprocess_shell(
        command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=cwd,
        env=env,
        start_new_session=True,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except (TimeoutError, asyncio.CancelledError):
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        raise
    return proc.returncode, (stdout.decode(errors="replace") + stderr.decode(errors="replace"))


RUN_WAIT = 30  # default wait for a command in Eurus's terminals (max 120)


def _host():
    from eurus.terminals import client  # lazily: the host starts on the first use

    return client.get()


async def terminal(
    context: RunContext,
    command: str,
    terminal_id: str = "eurus",
    wait: float = RUN_WAIT,
    host=None,
) -> str:
    """
    Run a shell command in one of Eurus's terminals (the terminal host, see eurus/terminals):
    typed into the real shell, so any client watching it sees it, and its output comes back.
    Waits up to `wait` seconds. If the host cannot start, a separate process (8 s).
    No fixed blocklist: the model decides.

    Args:
        command: The shell command to execute.
    """
    await emit(ET.TERMINAL_RUN, {"command": command})
    logger.info("terminal | command={} on={}", command[:60], terminal_id)

    browser = "playwright-cli" in command
    if browser:
        BROWSER_DIR.mkdir(parents=True, exist_ok=True)
        command = _browser_command(command)
        # Its snapshots land in the cwd: a subshell keeps the terminal's own folder.
        shell_command = f"(cd {BROWSER_DIR} && {command})"
    else:
        shell_command = command

    try:
        reply = await (host or _host()).call(
            "run", id=terminal_id, command=shell_command, wait=max(1.0, min(float(wait), 120.0))
        )
    except RuntimeError as e:  # the host answered: busy, bad id, … — the model reads it
        return f"Failed to run: {e}"
    except Exception as e:  # no host: run it apart, as before the terminals existed
        logger.warning("terminal host unavailable, running locally | {}", e)
        return await _local(command, browser)

    raw = str(reply.get("output", "")).strip()
    output = offload(raw, limit=OUTPUT_CAP) if raw else "(no output)"
    await emit(ET.TERMINAL_DONE, {"exit_code": None, "length": len(output)})
    if touch is not None:
        touch(terminal_id)  # the user is working with this terminal: its notices are in focus
    if reply.get("closed"):
        return f"The terminal closed (the shell exited).\n{output}"
    if reply.get("running"):
        command_id = reply.get("command_id")
        if command_id:
            launched[command_id] = {"terminal": terminal_id, "command": command}
            while len(launched) > 64:
                del launched[next(iter(launched))]
        note = f" (command_id {command_id}; you will be told when it ends)" if command_id else ""
        return f"Still running in terminal {terminal_id}{note} (output so far):\n{output}"
    return output


async def _local(command: str, browser: bool) -> str:
    try:
        code, raw = await _shell(
            command, BROWSER_TIMEOUT if browser else TIMEOUT, BROWSER_DIR if browser else None
        )
    except TimeoutError:
        logger.warning("terminal timeout | command={}", command[:60])
        return "Command timed out."
    except Exception as e:
        return f"Failed to run: {e}"
    output = offload(raw.strip(), limit=OUTPUT_CAP)
    await emit(ET.TERMINAL_DONE, {"exit_code": code, "length": len(output)})
    return f"Exit {code}:\n{output}"


async def terminal_list(host=None) -> str:
    reply = await (host or _host()).call("list")
    return json.dumps(reply["terminals"], ensure_ascii=False)


async def terminal_open(name: str = "", cwd: str = "", command: str = "", host=None) -> str:
    tid = f"eurus:{name}" if name else "eurus"
    args = {"id": tid}
    if cwd:
        args["cwd"] = cwd
    if command:
        args["command"] = command
    try:
        reply = await (host or _host()).call("open", **args)
    except RuntimeError as e:
        return f"Failed: {e}"
    return json.dumps({"id": tid, "created": reply.get("created", False)})


async def terminal_read(terminal_id: str, lines: int = 60, host=None) -> str:
    try:
        reply = await (host or _host()).call("read", id=terminal_id, lines=lines)
    except RuntimeError as e:
        return f"Failed: {e}"
    text = reply.get("output", "").strip() or "(empty)"
    if not reply.get("running"):  # what a finished command left is now in the conversation
        seen.update(c for c, info in launched.items() if info["terminal"] == terminal_id)
    state = "a process is running" if reply.get("running") else "at the prompt"
    return f"[{terminal_id}, {state}]\n{offload(text, limit=OUTPUT_CAP * 4)}"


async def terminal_close(terminal_id: str, host=None) -> str:
    try:
        await (host or _host()).call("close", id=terminal_id)
    except RuntimeError as e:
        return f"Failed: {e}"
    return f"Closed {terminal_id}."
