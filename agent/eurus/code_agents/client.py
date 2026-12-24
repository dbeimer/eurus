"""How an Eurus process talks to the ACP host: one Unix-socket connection, requests
matched by number, events (`notice`, `request`, `sessions`…) handed to listeners.

The ACP host is Eurus's own `python -m eurus.code_agents.host` (eurus/code_agents/host); Eurus
starts it when it does not answer. Contract: docs/acp.md.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
import subprocess
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path

from loguru import logger

from eurus.config.settings import child_env

DIR = Path("~/.eurus").expanduser()
SOCKET = DIR / "acp.sock"
HOST = [sys.executable, "-m", "eurus.code_agents.host"]
LOG = DIR / "acp.log"
# The ACP host reads the login shell's PATH before it listens.
START_TIMEOUT = 20.0
CALL_TIMEOUT = 30.0
RETRY = 3.0
# One JSON line per message: an `attach` replay runs to megabytes (asyncio's default is 64 KiB).
LINE_LIMIT = 64 * 1024 * 1024


class CoreUnavailable(ConnectionError):
    """No ACP host answers and it could not be started."""


class CoreClient:
    def __init__(self, path: Path = SOCKET, command: list[str] | None = None) -> None:
        self.path, self.command = path, command or HOST
        self.voice = False  # `hello {role: voice}`: this process speaks the end-of-turn notices
        self.listeners: list[Callable[[dict], object]] = []
        self.on_connect: list[Callable[[], Awaitable[None]]] = []
        self._writer: asyncio.StreamWriter | None = None
        self._pending: dict[int, asyncio.Future] = {}
        self._next = 0
        self._lock = asyncio.Lock()
        self._keeper: asyncio.Task | None = None
        self._closed = asyncio.Event()

    @property
    def connected(self) -> bool:
        return self._writer is not None and not self._writer.is_closing()

    async def _connect(self) -> None:
        if self.connected:
            return
        try:
            reader, writer = await asyncio.open_unix_connection(str(self.path), limit=LINE_LIMIT)
        except OSError:
            self._start_core()
            reader, writer = await self._wait()
        self._writer = writer
        self._closed.clear()
        asyncio.create_task(self._read(reader, writer))
        voice = {"role": "voice", "questions": True} if self.voice else {}
        hello = {"req": 0, "op": "hello", **voice}
        writer.write(json.dumps(hello).encode() + b"\n")
        for cb in list(self.on_connect):
            asyncio.create_task(cb())

    def _start_core(self) -> None:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG, "ab") as log:
            try:
                subprocess.Popen(
                    self.command,
                    env=child_env(),
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=log,
                    start_new_session=True,  # outlives this call's process
                )
            except OSError as exc:
                raise CoreUnavailable(f"ACP host could not start: {exc}") from None

    async def _wait(self):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + START_TIMEOUT
        while True:
            try:
                return await asyncio.open_unix_connection(str(self.path), limit=LINE_LIMIT)
            except OSError:
                if loop.time() > deadline:
                    raise CoreUnavailable("ACP host did not start") from None
                await asyncio.sleep(0.2)

    async def _read(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while line := await reader.readline():
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if "ev" in msg:
                    for cb in list(self.listeners):
                        try:
                            result = cb(msg)
                            if asyncio.iscoroutine(result):
                                asyncio.create_task(result)
                        except Exception as exc:
                            logger.warning("Core event listener failed | {}", exc)
                elif msg.get("req") == 0 and msg.get("host") != "python":
                    # A leftover host from another build (the old Rust eurus-acp) holds the
                    # socket: stop it, the reconnect starts Eurus' Python host, which restores
                    # the saved sessions.
                    pid = msg.get("pid")
                    logger.warning("ACP host pid {} is not Eurus' Python host: stopping it", pid)
                    if isinstance(pid, int) and pid > 1:
                        with contextlib.suppress(OSError):
                            os.kill(pid, signal.SIGTERM)
                elif (fut := self._pending.pop(msg.get("req"), None)) and not fut.done():
                    fut.set_result(msg)
        except (ValueError, ConnectionError) as exc:
            logger.warning("Core connection lost | {}", exc)
        finally:
            # Closed for real, so the ACP host moves this client's notices and viewers elsewhere.
            writer.close()
            self._writer = None
            self._closed.set()
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(ConnectionError("ACP host went away"))
            self._pending.clear()

    async def call(self, op: str, timeout: float = CALL_TIMEOUT, **args) -> dict:
        """One request; raises `RuntimeError` with the ACP host's message, `ConnectionError` when
        there is no ACP host."""
        async with self._lock:
            await self._connect()
            self._next += 1
            req = self._next
            fut = asyncio.get_running_loop().create_future()
            self._pending[req] = fut
            self._writer.write(json.dumps({"req": req, "op": op, **args}).encode() + b"\n")
        try:
            reply = await asyncio.wait_for(fut, timeout)
        finally:
            self._pending.pop(req, None)
        if "error" in reply and len(reply) <= 2:  # {"req", "error"}: the op failed
            raise RuntimeError(reply["error"])
        reply.pop("req", None)
        return reply

    def keep_alive(self) -> None:
        """Stay connected (events need it), reconnecting and restarting the ACP host if it dies."""
        if self._keeper is None or self._keeper.done():
            self._keeper = asyncio.create_task(self._keep())

    async def _keep(self) -> None:
        warned = False
        while True:
            try:
                async with self._lock:
                    await self._connect()
                warned = False
                await self._closed.wait()
            except Exception as exc:
                if not warned:
                    logger.info("ACP host not reachable, retrying | {}", exc)
                    warned = True
            await asyncio.sleep(RETRY)

    def close(self) -> None:
        if self._keeper is not None:
            self._keeper.cancel()
        with contextlib.suppress(Exception):
            if self._writer is not None:
                self._writer.close()


_client: CoreClient | None = None


def get() -> CoreClient:
    """The process's client (connects, and starts the ACP host, on the first call)."""
    global _client
    if _client is None:
        _client = CoreClient()
    return _client


def reset_for_tests(client=None) -> None:
    global _client
    if _client is not None and _client is not client and isinstance(_client, CoreClient):
        _client.close()
    _client = client
