"""Eurus against the real ACP host (`python -m eurus.code_agents.host`) and a fake ACP agent."""

import asyncio
import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from eurus.code_agents import ops
from eurus.code_agents.client import CoreClient

AGENT = Path(__file__).parents[1] / "fixtures/fake_acp_agent.py"


def start_host(home: Path) -> subprocess.Popen:
    env = {**os.environ, "HOME": str(home), "EURUS_ACP_SHELL_PATH": "0"}
    return subprocess.Popen(
        [sys.executable, "-m", "eurus.code_agents.host"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def stop(proc: subprocess.Popen) -> None:
    proc.kill()
    proc.wait()


@pytest.fixture
def core_home():
    home = Path(tempfile.mkdtemp(dir="/tmp", prefix="eurus-host-"))  # short socket path
    settings = home / "Library/Application Support/eurus"
    if sys.platform != "darwin":
        settings = home / ".config/eurus"
    settings.mkdir(parents=True)
    profile = {"id": "fake", "name": "fake", "command": sys.executable, "args": [str(AGENT)]}
    (settings / "acp-settings.json").write_text(
        json.dumps({"profiles": [profile], "activeProfileId": "fake", "keep": 1})
    )
    (home / "work").mkdir()
    procs = [start_host(home)]
    yield home, procs
    for p in procs:
        stop(p)
    shutil.rmtree(home, ignore_errors=True)


async def connect(home: Path) -> tuple[CoreClient, list[dict]]:
    sock = home / ".eurus/acp.sock"
    for _ in range(100):
        if sock.exists():
            break
        await asyncio.sleep(0.1)
    client = CoreClient(sock, [str(home / "no-bin")])
    client.voice = True
    events: list[dict] = []
    client.listeners.append(events.append)
    return client, events


async def wait_event(events: list[dict], ev: str, **match) -> dict:
    for _ in range(100):
        for e in events:
            if e["ev"] == ev and all(e.get(k) == v for k, v in match.items()):
                return e
        await asyncio.sleep(0.05)
    raise AssertionError(f"no {ev} {match} in {events}")


@pytest.mark.asyncio
async def test_create_send_permission_and_notice(core_home):
    home, _ = core_home
    client, events = await connect(home)
    created = await ops.call(client, "createAcpSession", {"cwd": str(home / "work")})
    assert created["success"] and created["ok"], created
    session = created["session"]
    listed = await ops.call(client, "listAcpSessions", {})
    assert [s["session"] for s in listed["sessions"]] == [session]

    inline = await ops.call(client, "sendToAcp", {"message": "hola", "waitForResponse": True})
    assert inline["success"] and "hola" in inline["response"]

    sent = await ops.call(client, "sendToAcp", {"message": "pide permiso", "session": session})
    assert sent["success"]
    request = (await wait_event(events, "request"))["request"]
    assert request["kind"] == "permission" and request["session"] == session
    assert (await client.call("list"))["sessions"][0]["state"] == "needs_permission"
    await client.call("respond", request=request["id"], option="ok")
    assert (await client.call("respond", request=request["id"], option="ok")) == {"ok": False}
    await wait_event(events, "resolved", request=request["id"], option="ok")
    notice = (await wait_event(events, "notice"))["notice"]
    assert notice["turnId"] == sent["turnId"] and notice["response"] == "permiso=ok"
    await client.call("ack", notice=notice["key"])
    await client.call("end", id=session)
    assert (await ops.call(client, "listAcpSessions", {}))["sessions"] == []
    client.close()


@pytest.mark.asyncio
async def test_attach_replay_history_options_hide_and_errors(core_home):
    home, _ = core_home
    client, events = await connect(home)
    opened = await client.call("open", cwd=str(home / "work"), isolate=False)
    sid = opened["session"]
    assert opened["existed"] is False and opened["init"]["sessionId"] == "s-new"
    assert (await client.call("open", id=sid))["existed"] is True
    attached = await client.call("attach", id=sid, sub="panel")
    assert attached["replay"] == [] and attached["busy"] is False

    done = await client.call("prompt", id=sid, content="uno", wait=5)
    assert done["response"].startswith("hecho: ")  # only the text after the last tool call
    ended = await wait_event(events, "turn_ended", sub="panel")
    assert ended["stopReason"] == "end_turn" and ended["id"] == sid
    updates = [e for e in events if e["ev"] == "update" and e.get("turnId")]
    assert {e["turnId"] for e in updates} == {ended["turnId"]}  # what the live voice follows
    assert updates[-1]["update"]["sessionUpdate"] == "agent_message_chunk"
    replay = (await client.call("attach", id=sid, sub="panel"))["replay"]
    assert [u["sessionUpdate"] for u in replay] == [
        "user_message_chunk",
        "tool_call",
        "agent_message_chunk",
    ]

    hist = await client.call("history", id=sid)
    assert hist["success"] and hist["sessions"][0]["sessionId"] == "s-old"
    loaded = await client.call("load", id=sid, sessionId="s-old")
    assert loaded["success"], loaded
    listed = (await client.call("list"))["sessions"][0]
    assert listed["title"] == "Vieja"

    opts = await client.call("options", id=sid)
    assert opts["profiles"] == ["fake"] and opts["session"] == sid
    await client.call("hide", id=sid)
    assert (await client.call("list"))["sessions"][0]["hidden"] is True
    assert (await client.call("cancel", id=sid)) == {"success": True}

    with pytest.raises(RuntimeError, match="unknown op"):
        await client.call("nope")
    with pytest.raises(RuntimeError, match="Unknown profile"):
        await client.call("open", profile="ghost")
    with pytest.raises(RuntimeError, match="Directory not found"):
        await client.call("open", cwd=str(home / "missing"))
    client.close()


@pytest.mark.asyncio
async def test_an_mcp_server_is_switched_off_for_one_session_and_stays_off(core_home):
    home, procs = core_home
    settings = next(home.rglob("acp-settings.json"))
    stored = json.loads(settings.read_text())
    servers = {
        "docs": {"command": "x", "codeAgents": True},
        "web": {"type": "http", "url": "http://x", "codeAgents": True},
    }
    settings.write_text(json.dumps({**stored, "mcpServers": servers}))
    client, _ = await connect(home)
    sid = (await client.call("open", cwd=str(home / "work"), isolate=False))["session"]
    other = (await client.call("open", cwd=str(home / "work"), isolate=False))["session"]
    both = [{"name": "docs", "on": True}, {"name": "web", "on": True}]
    assert (await client.call("mcp", id=sid))["servers"] == both
    await client.call("prompt", id=sid, content="uno", wait=5)
    off = await client.call("set_mcp", id=sid, name="web", on=False)
    assert off["servers"] == [both[0], {"name": "web", "on": False}]
    assert (await client.call("mcp", id=other))["servers"] == both
    replay = (await client.call("attach", id=sid, sub="p"))["replay"]
    assert replay[0]["content"]["text"] == "viejo docs"  # loaded again without it
    with pytest.raises(RuntimeError, match="MCP server not found"):
        await client.call("set_mcp", id=sid, name="nope", on=False)
    client.close()

    stop(procs[0])
    procs[0] = start_host(home)
    await asyncio.sleep(0.5)
    client, _ = await connect(home)
    for _ in range(100):
        with contextlib.suppress(RuntimeError):
            if (await client.call("mcp", id=sid))["servers"] == off["servers"]:
                break
        await asyncio.sleep(0.1)
    else:
        raise AssertionError("the switch was lost with the restart")
    client.close()


@pytest.mark.asyncio
async def test_isolated_session_gets_a_worktree_released_on_end(core_home):
    home, _ = core_home
    repo = home / "repo"
    repo.mkdir()
    for args in (
        ["init", "-q"],
        [
            "-c",
            "user.email=t@t",
            "-c",
            "user.name=t",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "i",
        ],
    ):
        subprocess.run(["git", *args], cwd=repo, check=True)
    client, _ = await connect(home)
    opened = await client.call("open", cwd=str(repo))
    assert opened["isolated"] is True and opened["branch"].startswith("eurus/")
    wt = Path(opened["cwd"])
    assert wt.is_dir() and str(wt).startswith(str(home / ".eurus/worktrees"))
    settings = next(home.rglob("acp-settings.json"))
    stored = json.loads(settings.read_text())
    assert stored["keep"] == 1 and stored["worktrees"][0]["path"] == str(wt)
    await client.call("end", id=opened["session"])
    for _ in range(50):
        if not wt.exists():
            break
        await asyncio.sleep(0.1)
    assert not wt.exists()  # clean and without commits: removed with its branch
    client.close()


@pytest.mark.asyncio
async def test_restart_restores_sessions_and_announces_the_cut_turn(core_home):
    home, procs = core_home
    client, events = await connect(home)
    sid = (await client.call("open", cwd=str(home / "work"), isolate=False))["session"]
    await client.call("prompt", id=sid, content="pide permiso")  # stays waiting
    await wait_event(events, "request")
    saved = json.loads((home / ".eurus/code-agents.json").read_text())["sessions"]
    assert saved[0]["id"] == sid and saved[0]["busy"] is True
    client.close()

    stop(procs[0])
    procs.append(start_host(home))
    (home / ".eurus/acp.sock").unlink(missing_ok=True)
    client, events = await connect(home)
    await client.call("hello", role="voice")
    notice = (await wait_event(events, "notice"))["notice"]
    assert notice["session"] == sid and notice["stopReason"] == "interrupted"
    for _ in range(50):
        listed = (await client.call("list"))["sessions"]
        if listed and listed[0]["connected"]:
            break
        await asyncio.sleep(0.1)
    assert listed[0]["session"] == sid and listed[0]["state"] == "idle"
    replay = (await client.call("attach", id=sid, sub="x"))["replay"]
    assert replay[0]["content"]["text"] == "viejo"  # session/load replayed the history
    client.close()


@pytest.mark.asyncio
async def test_restart_does_not_announce_old_subagents(core_home):
    home, procs = core_home
    client, events = await connect(home)
    sid = (await client.call("open", cwd=str(home / "work"), isolate=False))["session"]
    await client.call("prompt", id=sid, content="hola")
    await wait_event(events, "notice")
    client.close()

    stop(procs[0])
    (home / ".eurus/acp.sock").unlink(missing_ok=True)
    procs.append(start_host(home))
    client, events = await connect(home)
    await client.call("hello", role="voice")
    for _ in range(50):
        listed = (await client.call("list"))["sessions"]
        if listed and listed[0]["connected"]:
            break
        await asyncio.sleep(0.1)
    assert listed[0]["connected"]
    replay = (await client.call("attach", id=sid, sub="x"))["replay"]
    assert any(u.get("toolCallId") == "old-sub" for u in replay)  # the history was replayed
    assert [e for e in events if e["ev"] == "tool_call"] == []
    client.close()


@pytest.mark.asyncio
async def test_a_question_survives_a_host_restart_and_resumes_the_session(core_home):
    home, procs = core_home
    client, events = await connect(home)
    sid = (await client.call("open", cwd=str(home / "work"), isolate=False))["session"]
    await client.call("prompt", id=sid, content="preguntar")
    question = (await wait_event(events, "request"))["request"]
    assert question["kind"] == "question" and question["card"]["title"] == "¿A o B?"
    client.close()

    stop(procs[0])
    (home / ".eurus/acp.sock").unlink(missing_ok=True)
    procs.append(start_host(home))
    client, events = await connect(home)
    for _ in range(50):
        listed = (await client.call("list"))["sessions"]
        if listed and listed[0]["connected"]:
            break
        await asyncio.sleep(0.1)
    assert listed[0]["state"] == "waiting_answer"
    assert (await client.call("requests"))["requests"] == [question]
    blocked = await client.call("prompt", id=sid, content="sigue", turnId="turn-x")
    assert blocked["error"] == "waiting_answer"
    done = await client.call("respond", request=question["id"], option="a")
    assert done["ok"]
    await wait_event(events, "resolved", request=question["id"])
    assert (await client.call("requests"))["requests"] == []
    client.close()


@pytest.mark.asyncio
async def test_write_waits_for_the_card(core_home, tmp_path):
    home, _ = core_home
    client, events = await connect(home)
    target = home / "work/nota.txt"
    sid = (await client.call("open", cwd=str(home / "work"), isolate=False))["session"]
    await client.call("prompt", id=sid, content=f"escribir: {target}")
    request = (await wait_event(events, "request"))["request"]
    assert request["kind"] == "write" and request["isNew"] is True
    assert not target.exists()  # nothing touches disk before the card is accepted
    await client.call("respond", request=request["id"], accepted=True, content="editado")
    notice = (await wait_event(events, "notice"))["notice"]
    assert target.read_text() == "editado" and notice["response"] == "escrito"
    client.close()


@pytest.mark.asyncio
async def test_eurus_starts_the_python_host_itself(monkeypatch):
    """No host running: the client's default command starts this project's Python host."""
    from eurus.code_agents import client as core_client

    home = Path(tempfile.mkdtemp(dir="/tmp", prefix="eurus-host-"))
    settings = home / (
        "Library/Application Support/eurus" if sys.platform == "darwin" else ".config/eurus"
    )
    settings.mkdir(parents=True)
    profile = {"id": "fake", "name": "fake", "command": sys.executable, "args": [str(AGENT)]}
    (settings / "acp-settings.json").write_text(json.dumps({"profiles": [profile]}))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("EURUS_ACP_SHELL_PATH", "0")
    monkeypatch.setattr(core_client, "LOG", home / "acp.log")
    client = CoreClient(home / ".eurus/acp.sock")
    assert client.command == [sys.executable, "-m", "eurus.code_agents.host"]
    pid = None
    try:
        hello = await client.call("hello")
        pid = hello["pid"]
        assert hello["host"] == "python"
        created = await ops.call(client, "createAcpSession", {"cwd": str(home)})
        assert created["success"], created
        await client.call("end", id=created["session"])
    finally:
        client.close()
        if pid:
            os.kill(pid, 9)
        shutil.rmtree(home, ignore_errors=True)


@pytest.mark.asyncio
async def test_a_client_restarts_the_host_and_its_sessions_come_back(core_home):
    home, procs = core_home
    client, events = await connect(home)
    sid = (await client.call("open", cwd=str(home / "work"), isolate=False))["session"]
    await client.call("prompt", id=sid, content="pide permiso")  # mid-turn
    await wait_event(events, "request")
    with pytest.raises(RuntimeError, match=f"busy: {sid}"):
        await client.call("restart")
    assert (await client.call("restart", force=True))["ok"]
    assert procs[0].wait(timeout=5) == 0  # it stopped by itself
    client.close()

    procs.append(start_host(home))
    client, _ = await connect(home)
    for _ in range(50):
        listed = (await client.call("list"))["sessions"]
        if listed and listed[0]["connected"]:
            break
        await asyncio.sleep(0.1)
    assert listed[0]["session"] == sid
    client.close()
