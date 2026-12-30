import asyncio
import tempfile
from pathlib import Path

import pytest
import pytest_asyncio

from eurus.terminals import host as H
from eurus.terminals.client import TerminalHostClient


def test_ids():
    assert H.valid_id("eurus") and H.valid_id("eurus:logs-1") and H.valid_id("session:p1")
    assert not H.valid_id("eurus:") and not H.valid_id("eurus:Logs") and not H.valid_id("x")
    assert not H.valid_id("session:") and not H.valid_id("eurus:" + "a" * 33)


def test_plain_strips_escapes_and_carriage_returns():
    raw = b"\x1b[1;32mok\x1b[0m done\r\n\x1b]0;title\x07line\rLINE\n%   \r \r"
    assert H.plain(raw) == "ok done\nLINE\n%"


def test_command_output_drops_echo_and_prompt():
    raw = b"\x1b[?2004lgit branch\r\n* master\r\n  dev\r\n\x1b[32m~/repo\x1b[0m %"
    assert H.command_output(raw, False) == "* master\n  dev"
    assert H.command_output(b"pnpm dev\r\nready on :1420\r\nwatch", True) == "ready on :1420\nwatch"


@pytest_asyncio.fixture
async def client():
    # A short path: macOS caps Unix socket paths at 104 bytes.
    path = Path(tempfile.mkdtemp(dir="/tmp")) / "t.sock"
    host = H.Host()
    server = asyncio.create_task(H.serve(path, host))
    for _ in range(50):
        if path.exists():
            break
        await asyncio.sleep(0.05)
    yield TerminalHostClient(path)
    for t in list(host.terminals.values()):
        t.kill()
    server.cancel()


@pytest.mark.asyncio
async def test_run_read_busy_and_events(client):
    out = await client.call("run", id="eurus:t", command="echo hola", wait=10)
    assert out == {"output": "hola", "running": False}

    got: list[bytes] = []
    client.on_data[("eurus:t", "v1")] = got.append
    await client.call("attach", id="eurus:t", sub="v1")
    await asyncio.sleep(0.1)
    assert b"hola" in b"".join(got)  # the scrollback came first

    slow = await client.call("run", id="eurus:t", command="sleep 2; echo fin", wait=1)
    assert slow["running"] is True
    with pytest.raises(RuntimeError, match="busy"):
        await client.call("run", id="eurus:t", command="ls", wait=1)
    await asyncio.sleep(1.5)
    assert "fin" in (await client.call("read", id="eurus:t", lines=5))["output"]

    ids = [t["id"] for t in (await client.call("list"))["terminals"]]
    assert ids == ["eurus", "eurus:t"]

    closed: list[str] = []
    client.on_closed.append(closed.append)
    await client.call("close", id="eurus:t")
    await asyncio.sleep(0.1)
    assert closed == ["eurus:t"]
    with pytest.raises(RuntimeError, match="not running"):
        await client.call("read", id="eurus:t")


@pytest.mark.asyncio
async def test_exit_frees_the_terminal_and_cwd_is_used(client, tmp_path):
    await client.call("open", id="eurus:w", cwd=str(tmp_path))
    out = await client.call("run", id="eurus:w", command="pwd", wait=10)
    assert out["output"].endswith(tmp_path.name)
    closed: list[str] = []
    client.on_closed.append(closed.append)
    await client.call("input", id="eurus:w", data="ZXhpdAo=")  # "exit\n"
    for _ in range(50):
        if closed:
            break
        await asyncio.sleep(0.1)
    assert closed == ["eurus:w"]


@pytest.mark.asyncio
async def test_attach_replays_a_scrollback_larger_than_asyncio_default_limit(client):
    # A long-lived shell: its scrollback comes in one JSON line, far beyond 64 KiB.
    await client.call(
        "run", id="eurus:big", command="head -c 200000 /dev/zero | tr '\\0' a", wait=10
    )
    got: list[bytes] = []
    client.on_data[("eurus:big", "v1")] = got.append
    await client.call("attach", id="eurus:big", sub="v1")
    await asyncio.sleep(0.2)
    assert b"".join(got).count(b"a") >= 200000
    assert (await client.call("list"))["terminals"]  # the connection survived


@pytest.mark.asyncio
async def test_closing_the_last_viewer_ends_the_shell_except_eurus(client):
    closed: list[str] = []
    client.on_closed.append(closed.append)
    for tid in ("eurus", "eurus:dev"):
        await client.call("attach", id=tid, sub="v1")
        await client.call("attach", id=tid, sub="v2")
        await client.call("detach", id=tid, sub="v1", close=True)  # another viewer remains
        await client.call("detach", id=tid, sub="v2", close=True)
    await asyncio.sleep(0.1)
    assert closed == ["eurus:dev"]
    ids = [t["id"] for t in (await client.call("list"))["terminals"] if t["alive"]]
    assert ids == ["eurus"]


@pytest.mark.asyncio
async def test_a_command_that_outlives_the_wait_broadcasts_done_with_its_output(client):
    done: list[dict] = []
    client.on_done.append(done.append)
    slow = await client.call("run", id="eurus:w", command="sleep 2; echo listo", wait=1)
    assert slow["running"] is True and slow["command_id"].startswith("c")
    assert done == []  # still running
    for _ in range(60):
        if done:
            break
        await asyncio.sleep(0.1)
    assert [(d["id"], d["command_id"], d["output"]) for d in done] == [
        ("eurus:w", slow["command_id"], "listo")
    ]
    quick = await client.call("run", id="eurus:w", command="echo hola", wait=5)
    assert "command_id" not in quick and len(done) == 1  # finished inside the wait: no event


@pytest.mark.asyncio
async def test_open_terminals_come_back_with_the_next_host(tmp_path):
    state, work = tmp_path / "terminals.json", tmp_path / "work"
    work.mkdir()
    gone = tmp_path / "gone"
    gone.mkdir()
    first = H.Host(state)
    first.open("eurus:a", str(work), "Obra")
    first.open("eurus:b", str(gone))
    first.open("eurus:c", str(work))
    await first.handle(0, {"op": "close", "id": "eurus:c"})  # closed on purpose: forgotten
    for t in list(first.terminals.values()):  # the host dies: its shells with it
        t.kill()
        first._exited(t)
    gone.rmdir()

    second = H.Host(state)
    second.reopen()
    try:
        assert sorted(second.terminals) == ["eurus:a", "eurus:b"]
        a, b = second.terminals["eurus:a"], second.terminals["eurus:b"]
        assert (a.cwd, a.title, b.cwd) == (str(work), "Obra", str(Path.home()))
    finally:
        for t in list(second.terminals.values()):
            t.kill()
