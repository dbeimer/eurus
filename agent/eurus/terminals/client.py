"""How an agent process talks to the terminal host (`host.py`): one Unix-socket connection per
process, requests matched by number, events (`data`, `closed`) handed to callbacks.

`get()` returns the shared client, starting the host if nobody answers on the socket.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from eurus.config.settings import child_env
from eurus.terminals.host import SCROLLBACK_MAX, SOCKET, WAIT_MAX

START_TIMEOUT = 5.0
LOG = Path("~/.eurus/terminals.log").expanduser()
# One JSON line can carry the whole scrollback in base64 (attach): asyncio's 64 KiB default
# killed the reader on a long-lived shell.
LINE_LIMIT = 2 * SCROLLBACK_MAX


class TerminalHostClient:
    def __init__(self, path: Path = SOCKET) -> None:
        self.path = path
        self._writer: asyncio.StreamWriter | None = None
        self._reader_task: asyncio.Task | None = None
        self._pending: dict[int, asyncio.Future] = {}
        self._next = 0
        self._lock = asyncio.Lock()
        self.on_data: dict[tuple[str, str], Callable[[bytes], None]] = {}  # (id, viewer)
        self.on_closed: list[Callable[[str], None]] = []
        self.on_done: list[Callable[[dict], None]] = []  # a command `run` left running ended

    async def _connect(self) -> None:
        if self._writer is not None and not self._writer.is_closing():
            return
        try:
            reader, writer = await asyncio.open_unix_connection(str(self.path), limit=LINE_LIMIT)
        except OSError:
            _start_host(self.path)
            reader, writer = await _wait_for_host(self.path)
        self._writer = writer
        self._reader_task = asyncio.create_task(self._read(reader))

    async def _read(self, reader: asyncio.StreamReader) -> None:
        try:
            while line := await reader.readline():
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if "ev" in msg:
                    self._event(msg)
                elif (fut := self._pending.pop(msg.get("req"), None)) and not fut.done():
                    fut.set_result(msg)
        finally:
            self._writer = None
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(ConnectionError("terminal host went away"))
            self._pending.clear()

    def _event(self, msg: dict) -> None:
        if msg["ev"] == "data":
            cb = self.on_data.get((msg.get("id"), msg.get("sub")))
            if cb is not None:
                cb(base64.b64decode(msg.get("data") or ""))
        elif msg["ev"] == "closed":
            for cb in list(self.on_closed):
                cb(str(msg.get("id")))
        elif msg["ev"] == "done":
            for cb in list(self.on_done):
                cb(msg)

    async def call(self, op: str, **args) -> dict:
        """One request; raises `RuntimeError` with the host's message on failure."""
        async with self._lock:
            await self._connect()
            self._next += 1
            req = self._next
            fut = asyncio.get_running_loop().create_future()
            self._pending[req] = fut
            self._writer.write(json.dumps({"req": req, "op": op, **args}).encode() + b"\n")
        timeout = (float(args.get("wait") or 30) + 15) if op == "run" else 15
        try:
            reply = await asyncio.wait_for(fut, min(timeout, WAIT_MAX + 15))
        finally:
            self._pending.pop(req, None)
        if "error" in reply:
            raise RuntimeError(reply["error"])
        reply.pop("req", None)
        return reply


def _start_host(path: Path) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "ab") as log:
        subprocess.Popen(
            [sys.executable, "-m", "eurus.terminals.host", str(path)],
            env=child_env(),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            start_new_session=True,  # outlives this call's process
        )


async def _wait_for_host(path: Path):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + START_TIMEOUT
    while True:
        try:
            return await asyncio.open_unix_connection(str(path), limit=LINE_LIMIT)
        except OSError:
            if loop.time() > deadline:
                raise ConnectionError("terminal host did not start") from None
            await asyncio.sleep(0.1)


_client: TerminalHostClient | None = None


def get() -> TerminalHostClient:
    """The process's client (connects, and starts the host, on the first call)."""
    global _client
    if _client is None:
        _client = TerminalHostClient()
    return _client


def reset_for_tests(client: TerminalHostClient | None = None) -> None:
    global _client
    with contextlib.suppress(Exception):
        if _client is not None and _client._writer is not None:
            _client._writer.close()
    _client = client
