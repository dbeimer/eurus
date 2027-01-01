"""The terminal host: every shell of Eurus lives here, in one process for all the calls.

The agent runs one process per call (and the desktop and the phone are in different calls), so
the shells cannot live in it: they would die when the call ends and two calls would not see the
same ones. This process owns them; agent processes reach it over a Unix socket (`client.py`).

Protocol: one JSON object per line. Requests `{"req": n, "op": ..., ...}` get
`{"req": n, ...}` back (`{"req": n, "error": "..."}` on failure). Events, unrequested:
`{"ev": "data", "id", "sub", "data": <base64>}` for an attached viewer and
`{"ev": "closed", "id"}` when a shell ends, and `{"ev": "done", "id", "command_id", "output"}`
when a command that `run` left running (`running: true`, with its `command_id`) finishes.

Ids: `eurus` (Eurus's own), `eurus:<name>` (named ones) and `session:<panelId>` (a code-agent
session's, created with the session's folder). Start: `python -m eurus.terminals.host`.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import fcntl
import json
import os
import pty
import re
import signal
import struct
import sys
import termios
import time
from pathlib import Path

SOCKET = Path("~/.eurus/terminals.sock").expanduser()
SCROLLBACK_MAX = 1024 * 1024
READ_BLOCK = 16 * 1024
RUN_OUTPUT_MAX = 12 * 1024  # what `run` returns; a LiveKit RPC reply stops at 15 KiB
READ_LINES_MAX = 200
QUIET = 0.15  # no output this long, with the shell back in the foreground = command finished
WAIT_MAX = 120.0

_NAME = re.compile(r"[a-z0-9-]{1,32}")
_ESC = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"  # CSI
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"  # OSC
    r"|\x1b[PX^_][^\x1b]*\x1b\\"  # DCS, SOS, PM, APC
    r"|\x1b[ -/]*[0-~]"  # the rest
)


def valid_id(tid: str) -> bool:
    if tid == "eurus":
        return True
    kind, _, rest = tid.partition(":")
    return (kind == "eurus" and bool(_NAME.fullmatch(rest))) or (kind == "session" and bool(rest))


def plain(raw: bytes) -> str:
    """Terminal bytes → text: no escape sequences, no carriage returns, no control bytes."""
    text = _ESC.sub("", raw.decode("utf-8", errors="replace"))
    lines = []
    for line in text.split("\n"):
        # A bare `\r` rewrites the line: keep what was written last on it.
        last = next((p for p in reversed(line.split("\r")) if p.strip()), "")
        lines.append("".join(c for c in last if c == "\t" or c.isprintable()).rstrip())
    return "\n".join(lines)


def command_output(raw: bytes, running: bool) -> str:
    """What a command printed: without the echoed command line and, once done, the new prompt."""
    text = plain(raw)
    body = text.split("\n", 1)[1] if "\n" in text else ""
    if not running:
        body = body.rsplit("\n", 1)[0] if "\n" in body else ""
    body = body.rstrip()
    if len(body.encode()) > RUN_OUTPUT_MAX:
        body = "[…]\n" + body.encode()[-RUN_OUTPUT_MAX:].decode("utf-8", errors="ignore")
    return body


class Terminal:
    """One shell in a real PTY. Output goes to the scrollback and to every subscriber."""

    def __init__(self, tid: str, cwd: str, title: str, on_exit) -> None:
        self.id, self.cwd, self.title = tid, cwd, title
        self.scrollback = bytearray()
        self.written = 0  # bytes ever read: `run` takes what came after its mark
        self.last_data = self.started = time.monotonic()
        self.subs: dict[tuple[int, str], callable] = {}  # (connection, viewer) -> send(bytes)
        self._on_exit = on_exit
        shell = os.environ.get("SHELL") or "/bin/zsh"
        if not Path(shell).exists():
            shell = "/bin/zsh"
        env = {k: v for k, v in os.environ.items() if not k.startswith("EURUS_")}
        env.update(TERM="xterm-256color", COLORTERM="truecolor")
        pid, fd = pty.fork()
        if pid == 0:  # the child: become the user's login shell, nothing else
            try:
                os.chdir(cwd)
                os.execvpe(shell, [shell, "-l"], env)
            finally:
                os._exit(127)
        self.pid, self.fd = pid, fd
        os.set_blocking(fd, False)
        self.resize(80, 24)
        asyncio.get_running_loop().add_reader(fd, self._readable)

    def _readable(self) -> None:
        try:
            data = os.read(self.fd, READ_BLOCK)
        except OSError:
            data = b""
        if not data:
            self.kill()
            self._on_exit(self)
            return
        self.scrollback += data
        if len(self.scrollback) > SCROLLBACK_MAX:
            del self.scrollback[: len(self.scrollback) - SCROLLBACK_MAX]
        self.written += len(data)
        self.last_data = time.monotonic()
        for send in list(self.subs.values()):
            send(data)

    def tail(self, n: int) -> bytes:
        return bytes(self.scrollback[-n:]) if n > 0 else b""

    def busy(self) -> bool:
        """Something other than the shell owns the foreground (a command is running)."""
        try:
            return os.tcgetpgrp(self.fd) != self.pid
        except OSError:
            return False

    def write(self, data: bytes) -> None:
        os.write(self.fd, data)

    def type_line(self, command: str) -> int:
        """Types `command` + Enter as the user would (after clearing a half-typed line)."""
        if self.busy():
            raise ValueError("busy: a process is running in the foreground of this terminal")
        mark = self.written
        self.write(b"\x15" + command.encode() + b"\n")
        return mark

    def resize(self, cols: int, rows: int) -> None:
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def kill(self) -> None:
        """SIGHUP to the shell's process group (it leads its own session), then the PTY closes."""
        if self.fd < 0:
            return
        with contextlib.suppress(Exception):
            asyncio.get_running_loop().remove_reader(self.fd)
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(self.pid, signal.SIGHUP)
        with contextlib.suppress(OSError):
            os.close(self.fd)
        self.fd = -1
        with contextlib.suppress(ChildProcessError):
            os.waitpid(self.pid, os.WNOHANG)


class Host:
    def __init__(self, state: Path | None = None) -> None:
        self.terminals: dict[str, Terminal] = {}
        # Where the open terminals are written (`[{id, cwd, title}]`) so a restarted host opens
        # them again; None keeps nothing.
        self.state = state
        self.saved: dict[str, dict] = {}
        self.connections: dict[int, asyncio.StreamWriter] = {}
        self._commands = 0  # ids of the commands `run` left running
        self._watching: set[asyncio.Task] = set()

    # ── Terminals ───────────────────────────────────────────────────────────

    def open(
        self, tid: str, cwd: str | None = None, title: str | None = None
    ) -> tuple[Terminal, bool]:
        if not valid_id(tid):
            raise ValueError(f"Invalid terminal id {tid}")
        if tid in self.terminals:
            return self.terminals[tid], False
        home = str(Path.home())
        folder = str(Path(cwd).expanduser()) if cwd else home
        if not Path(folder).is_dir():
            raise ValueError(f"No such directory {cwd}")
        if not title:
            name = tid.partition(":")[2]
            title = (
                "Eurus"
                if tid == "eurus"
                else name
                if tid.startswith("eurus:")
                else Path(folder).name
            )
        t = Terminal(tid, folder, title, self._exited)
        self.terminals[tid] = t
        self.saved[tid] = {"id": tid, "cwd": folder, "title": title}
        self._save()
        return t, True

    def _save(self) -> None:
        if self.state is None:
            return
        tmp = self.state.with_suffix(".json.tmp")
        with contextlib.suppress(OSError):
            tmp.write_text(json.dumps(list(self.saved.values()), indent=2, ensure_ascii=False))
            tmp.replace(self.state)

    def _forget(self, tid: str) -> None:
        """Closed on purpose: it does not come back with the next host."""
        if self.saved.pop(tid, None):
            self._save()

    def reopen(self) -> None:
        """The terminals the last host had open come back in their folder (`$HOME` if it is
        gone) with their title. Their processes died with that host."""
        if self.state is None:
            return
        try:
            entries = json.loads(self.state.read_text())
        except (OSError, ValueError):
            return
        for e in entries if isinstance(entries, list) else []:
            try:
                cwd = e.get("cwd")
                self.open(str(e["id"]), cwd if cwd and Path(cwd).is_dir() else None, e.get("title"))
            except Exception as exc:  # one bad entry does not keep the host from starting
                print(f"[terminals] not reopened: {e!r}: {exc}", file=sys.stderr, flush=True)

    # ponytail: a shell the user left with `exit` also comes back; it cannot be told apart
    # from one killed with the host. Forget it here if that ever bothers.
    def _exited(self, t: Terminal) -> None:
        if self.terminals.get(t.id) is t:
            del self.terminals[t.id]
            self._broadcast({"ev": "closed", "id": t.id})

    def _get(self, tid: str) -> Terminal:
        t = self.terminals.get(tid)
        if t is None:
            raise ValueError("terminal not running")
        return t

    def list(self) -> list[dict]:
        out = (
            []
            if "eurus" in self.terminals
            else [{"id": "eurus", "title": "Eurus", "cwd": str(Path.home()), "alive": False}]
        )
        for tid in sorted(self.terminals, key=lambda k: (k != "eurus", k)):
            t = self.terminals[tid]
            out.append({"id": tid, "title": t.title, "cwd": t.cwd, "alive": True})
        return out

    async def run(self, tid: str, command: str, wait: float) -> dict:
        wait = min(max(float(wait), 1.0), WAIT_MAX)
        t, _ = self.open(tid)
        # A young shell: let the login rc and the first prompt settle, they are not output.
        until = t.started + 3
        while time.monotonic() < until:
            await asyncio.sleep(0.1)
            if t.written and time.monotonic() - t.last_data >= 0.3:
                break
        mark = t.type_line(command)
        deadline = time.monotonic() + wait
        await asyncio.sleep(QUIET)
        while True:
            await asyncio.sleep(0.1)
            if self.terminals.get(tid) is not t:
                return {"output": "", "running": False, "closed": True}
            if not t.busy() and time.monotonic() - t.last_data >= QUIET:
                running = False
                break
            if time.monotonic() >= deadline:
                running = True
                break
        reply = {"output": command_output(t.tail(t.written - mark), running), "running": running}
        if running:  # nobody would say when it ends: watch it and broadcast `done`
            self._commands += 1
            reply["command_id"] = f"c{self._commands}"
            task = asyncio.create_task(self._watch(t, mark, reply["command_id"]))
            self._watching.add(task)
            task.add_done_callback(self._watching.discard)
        return reply

    async def _watch(self, t: Terminal, mark: int, command_id: str) -> None:
        """The command that outlived `run`'s wait: when the shell is back and quiet, say so."""
        while True:
            await asyncio.sleep(0.2)
            if self.terminals.get(t.id) is not t:
                return  # the shell ended: `closed` already went out
            if not t.busy() and time.monotonic() - t.last_data >= QUIET:
                break
        self._broadcast(
            {
                "ev": "done",
                "id": t.id,
                "command_id": command_id,
                "output": command_output(t.tail(t.written - mark), False),
            }
        )

    def read(self, tid: str, lines: int) -> dict:
        t = self._get(tid)
        text = plain(bytes(t.scrollback)).split("\n")
        n = min(max(int(lines), 1), READ_LINES_MAX)
        return {"id": tid, "output": "\n".join(text[-n:]), "running": t.busy()}

    # ── Connections ─────────────────────────────────────────────────────────

    def _send(self, conn: int, msg: dict) -> None:
        writer = self.connections.get(conn)
        if writer is not None and not writer.is_closing():
            writer.write(json.dumps(msg).encode() + b"\n")

    def _broadcast(self, msg: dict) -> None:
        for conn in list(self.connections):
            self._send(conn, msg)

    def attach(self, conn: int, tid: str, sub: str, cwd: str | None, title: str | None) -> dict:
        t, _ = self.open(tid, cwd, title)

        def send(data: bytes) -> None:
            self._send(
                conn, {"ev": "data", "id": tid, "sub": sub, "data": base64.b64encode(data).decode()}
            )

        send(b"\x1b[0m" + bytes(t.scrollback))  # then live: contiguous, same loop
        t.subs[(conn, sub)] = send
        return {"id": tid}

    def detach(self, conn: int, tid: str, sub: str, close: bool = False) -> None:
        """Stop one viewer. `close`: the user closed its window, so the shell ends too once
        nobody else watches it; Eurus's own terminal (`eurus`) always stays."""
        t = self.terminals.get(tid)
        if t is None:
            return
        t.subs.pop((conn, sub), None)
        if close and tid != "eurus" and not t.subs:
            self._forget(tid)
            t.kill()
            self._exited(t)

    async def handle(self, conn: int, msg: dict) -> dict:
        op, tid = msg.get("op"), str(msg.get("id") or "eurus")
        if op == "list":
            return {"terminals": self.list()}
        if op == "open":
            t, created = self.open(tid, msg.get("cwd"), msg.get("title"))
            if msg.get("command"):
                t.type_line(str(msg["command"]))
            return {"id": tid, "created": created}
        if op == "attach":
            return self.attach(
                conn, tid, str(msg.get("sub") or ""), msg.get("cwd"), msg.get("title")
            )
        if op == "detach":
            self.detach(conn, tid, str(msg.get("sub") or ""), bool(msg.get("close")))
            return {"ok": True}
        if op == "input":
            self._get(tid).write(base64.b64decode(msg.get("data") or ""))
            return {"ok": True}
        if op == "resize":
            cols, rows = int(msg.get("cols") or 0), int(msg.get("rows") or 0)
            if not (0 < cols <= 1000 and 0 < rows <= 1000):
                raise ValueError("Invalid size")
            self._get(tid).resize(cols, rows)
            return {"ok": True}
        if op == "run":
            if not msg.get("command"):
                raise ValueError("Missing command")
            return await self.run(tid, str(msg["command"]), msg.get("wait") or 30)
        if op == "read":
            return self.read(tid, msg.get("lines") or 60)
        if op == "close":
            self._forget(tid)
            t = self._get(tid)
            t.kill()
            self._exited(t)
            return {"id": tid}
        raise ValueError(f"Unknown op {op}")

    async def serve_connection(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        conn = id(writer)
        self.connections[conn] = writer

        async def answer(msg: dict) -> None:
            try:
                reply = await self.handle(conn, msg)
            except Exception as e:  # every failure goes back to the caller as text
                reply = {"error": str(e)}
            self._send(conn, {"req": msg.get("req"), **reply})

        try:
            while line := await reader.readline():
                with contextlib.suppress(json.JSONDecodeError):
                    asyncio.create_task(answer(json.loads(line)))
        finally:
            self.connections.pop(conn, None)
            for t in self.terminals.values():
                for key in [k for k in t.subs if k[0] == conn]:
                    t.subs.pop(key, None)
            writer.close()


async def serve(path: Path = SOCKET, host: Host | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):  # another host already answers there: leave it
        _, w = await asyncio.open_unix_connection(str(path))
        w.close()
        return
    path.unlink(missing_ok=True)
    host = host or Host(path.with_suffix(".json"))
    host.reopen()
    server = await asyncio.start_unix_server(host.serve_connection, str(path))
    os.chmod(path, 0o600)  # the user's shells: only the user's processes may connect
    # ponytail: lives until killed; the shells with it. An idle timeout if it ever matters.
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        asyncio.run(serve(Path(sys.argv[1]) if len(sys.argv) > 1 else SOCKET))
    except KeyboardInterrupt:
        pass
