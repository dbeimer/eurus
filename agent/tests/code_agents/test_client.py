import asyncio
import json

import pytest

from eurus.code_agents.client import CoreClient, CoreUnavailable


@pytest.fixture
def short_dir(tmp_path_factory):
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory(dir="/tmp") as d:  # unix socket paths must be short
        yield Path(d)


async def serve(path, seen):
    async def handle(reader, writer):
        while line := await reader.readline():
            msg = json.loads(line)
            seen.append(msg)
            if msg["op"] == "fail":
                out = {"req": msg["req"], "error": "nope"}
            else:
                out = {"req": msg["req"], "ok": True}
                if msg["op"] == "attach":  # a long replay is one line of megabytes
                    out["replay"] = "x" * 2_000_000
                writer.write(json.dumps({"ev": "sessions"}).encode() + b"\n")
            writer.write(json.dumps(out).encode() + b"\n")
            await writer.drain()

    return await asyncio.start_unix_server(handle, str(path))


@pytest.mark.asyncio
async def test_requests_errors_events_and_voice_hello(short_dir):
    seen, events = [], []
    server = await serve(short_dir / "c.sock", seen)
    c = CoreClient(short_dir / "c.sock", [str(short_dir / "bin")])
    c.voice = True
    c.listeners.append(events.append)
    assert await c.call("list") == {"ok": True}
    assert len((await c.call("attach"))["replay"]) == 2_000_000
    with pytest.raises(RuntimeError, match="nope"):
        await c.call("fail")
    await asyncio.sleep(0.05)
    assert seen[0] == {"req": 0, "op": "hello", "role": "voice", "questions": True}
    assert {"ev": "sessions"} in events
    c.close()
    server.close()


@pytest.mark.asyncio
async def test_foreign_host_is_stopped(short_dir):
    stale = await asyncio.create_subprocess_exec("sleep", "30")  # stands in for the old eurus-acp

    async def handle(reader, writer):
        await reader.readline()
        writer.write(json.dumps({"req": 0, "ok": True, "pid": stale.pid}).encode() + b"\n")
        await writer.drain()

    server = await asyncio.start_unix_server(handle, str(short_dir / "r.sock"))
    c = CoreClient(short_dir / "r.sock", [str(short_dir / "missing-bin")])
    await c._connect()
    assert await asyncio.wait_for(stale.wait(), 5) != 0
    c.close()
    server.close()


@pytest.mark.asyncio
async def test_no_core_installed(short_dir):
    c = CoreClient(short_dir / "none.sock", [str(short_dir / "missing-bin")])
    with pytest.raises(CoreUnavailable):
        await c.call("list")
