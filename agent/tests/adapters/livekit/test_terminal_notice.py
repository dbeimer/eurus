import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from eurus.adapters.livekit import terminal_notice
from eurus.application import proactive
from eurus.application.mailbox import Drop, Entry, Keep
from eurus.terminals.client import TerminalHostClient
from eurus.tools import terminal_tool
from tests.adapters.livekit.test_acp_rpc import make_runtime


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(proactive, "GRACE", 0)
    terminal_tool.launched.clear()
    terminal_tool.seen.clear()
    yield
    terminal_tool.touch = None


def wired(agent_state="speaking"):
    runtime, _ = make_runtime(agent_state=agent_state)
    runtime._spawn = lambda coro: asyncio.ensure_future(coro)
    client = TerminalHostClient.__new__(TerminalHostClient)
    client.on_done = []
    terminal_notice.register(runtime, client)
    return runtime, client


@pytest.mark.asyncio
async def test_only_commands_launched_by_eurus_announce_their_end():
    runtime, client = wired()
    terminal_tool.launched["c1"] = {"terminal": "eurus", "command": "cargo build --release"}
    done = client.on_done[0]
    done({"id": "eurus", "command_id": "c1", "output": "Finished release"})
    done({"id": "eurus", "command_id": "c9", "output": "typed by the user"})
    await asyncio.sleep(0)
    [entry] = runtime.proactive.entries
    assert (entry.source, entry.kind, entry.subject) == ("terminal", "command_done", "eurus")
    assert entry.origin == ("eurus", "c1") and entry.text == "Finished release"
    source = runtime.proactive.source("terminal")
    assert source.topic(entry) == "cargo build --release" and source.name(entry) == "terminal eurus"
    assert source.open_subjects() == {"eurus"}


@pytest.mark.asyncio
async def test_the_notice_is_said_with_the_common_format_and_the_tool_touch_is_wired():
    runtime, client = wired(agent_state="listening")
    terminal_tool.launched["c1"] = {"terminal": "eurus", "command": "make"}
    terminal_tool.launched["c2"] = {"terminal": "eurus:logs", "command": "tail -f x"}  # not alone
    client.on_done[0]({"id": "eurus", "command_id": "c1", "output": "ok"})
    for _ in range(20):
        await asyncio.sleep(0.01)
    task = runtime.proactive.task
    assert task is not None
    instructions = runtime.session.generate_reply.call_args.kwargs["instructions"]
    assert "[notification] sobre «make» (terminal eurus): ok" in instructions
    assert terminal_tool.touch == runtime.proactive.touch


@pytest.mark.asyncio
async def test_a_result_the_user_already_heard_is_dropped_and_an_end_obsoletes_running():
    runtime, _ = wired()
    source = runtime.proactive.source("terminal")
    done = Entry(
        "terminal", "command_done", ("eurus", "c1"), subject="eurus", origin=("eurus", "c1")
    )
    running = Entry("terminal", "command_running", ("eurus", "c1"), origin=("eurus", "c1"))
    assert isinstance(await source.check(done), Keep)
    terminal_tool.seen.add("c1")  # Eurus read the terminal after the command ended
    assert isinstance(await source.check(done), Drop)
    assert source.merge(running, done).obsolete and source.contradicts(running, done)
    assert not source.contradicts(done, running)


@pytest.mark.asyncio
async def test_the_tool_returns_the_command_id_and_touches_the_terminal():
    touched = []
    terminal_tool.touch = touched.append
    host = SimpleNamespace(
        call=AsyncMock(return_value={"output": "ready", "running": True, "command_id": "c7"})
    )
    out = await terminal_tool.terminal(None, "pnpm dev", host=host)
    assert "command_id c7" in out and "you will be told when it ends" in out
    assert terminal_tool.launched["c7"] == {"terminal": "eurus", "command": "pnpm dev"}
    assert touched == ["eurus"]
    read = SimpleNamespace(call=AsyncMock(return_value={"output": "done", "running": False}))
    await terminal_tool.terminal_read("eurus", 10, read)
    assert "c7" in terminal_tool.seen
