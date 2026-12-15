import asyncio
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio

from eurus.adapters.livekit.terminal_relay import TerminalRelay
from eurus.terminals import host as H
from eurus.terminals.client import TerminalHostClient


class FakeWriter:
    def __init__(self):
        self.data, self.closed = bytearray(), False

    async def write(self, b):
        self.data += b

    async def aclose(self, **_):
        self.closed = True


class FakeParticipant:
    def __init__(self):
        self.handlers, self.streams, self.rpcs = {}, [], []

    def register_rpc_method(self, name, handler):
        self.handlers[name] = handler

    async def stream_bytes(self, name, *, topic, destination_identities):
        w = FakeWriter()
        self.streams.append((topic, destination_identities, w))
        return w

    async def perform_rpc(self, *, destination_identity, method, payload):
        self.rpcs.append((destination_identity, method, json.loads(payload)))


class FakeRoom:
    def __init__(self):
        self.local_participant = FakeParticipant()

    def on(self, *_):
        pass


@pytest_asyncio.fixture
async def relay():
    path = Path(tempfile.mkdtemp(dir="/tmp")) / "t.sock"
    host = H.Host()
    server = asyncio.create_task(H.serve(path, host))
    while not path.exists():
        await asyncio.sleep(0.05)
    room = FakeRoom()
    r = TerminalRelay(room, TerminalHostClient(path))
    r.register()
    yield r, room.local_participant
    for t in list(host.terminals.values()):
        t.kill()
    server.cancel()


async def rpc(p, method, caller="phone", **args):
    data = SimpleNamespace(payload=json.dumps(args), caller_identity=caller)
    return json.loads(await p.handlers[method](data))


@pytest.mark.asyncio
async def test_viewer_gets_scrollback_then_live_and_closed(relay):
    r, p = relay
    await r.host.call("run", id="eurus:r", command="echo antes", wait=10)
    assert await rpc(p, "terminalOpen", id="eurus:r") == {"id": "eurus:r"}
    await rpc(p, "terminalInput", id="eurus:r", data="ZWNobyBkZXNwdWVzCg==")  # echo despues
    await asyncio.sleep(0.6)
    topic, dest, w = p.streams[0]
    assert (topic, dest) == ("terminal/eurus:r", ["phone"])
    assert w.data.index(b"antes") < w.data.index(b"despues")

    assert await rpc(p, "terminalResize", id="eurus:r", cols=40, rows=20) == {"ok": True}
    assert "error" in await rpc(p, "terminalResize", id="eurus:r", cols=0, rows=20)

    assert await rpc(p, "terminalClose", id="eurus:r") == {"ok": True}
    await asyncio.sleep(0.2)
    assert ("phone", "terminalClosed", {"id": "eurus:r"}) in p.rpcs
    assert w.closed


@pytest.mark.asyncio
async def test_list_and_errors(relay):
    _, p = relay
    ids = [t["id"] for t in (await rpc(p, "terminalList"))["terminals"]]
    assert ids[0] == "eurus"
    assert "not running" in (await rpc(p, "terminalInput", id="eurus:nadie", data=""))["error"]
