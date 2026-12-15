import pytest

from eurus.tools import terminal_tool

PROFILE = terminal_tool.BROWSER_DIR / "profile"


class FakeHost:
    def __init__(self, reply=None, error=None):
        self.calls, self.reply, self.error = [], reply or {}, error

    async def call(self, op, **args):
        self.calls.append((op, args))
        if self.error:
            raise self.error
        return dict(self.reply)


@pytest.mark.asyncio
async def test_runs_in_the_eurus_terminal():
    host = FakeHost({"output": "* master", "running": False})
    assert await terminal_tool.terminal(None, "git branch", host=host) == "* master"
    assert host.calls == [("run", {"id": "eurus", "command": "git branch", "wait": 30})]


@pytest.mark.asyncio
async def test_other_terminal_and_wait_are_passed_and_clamped():
    host = FakeHost({"output": "", "running": False})
    await terminal_tool.terminal(None, "ls", "eurus:logs", 999, host=host)
    assert host.calls[0][1]["id"] == "eurus:logs" and host.calls[0][1]["wait"] == 120


@pytest.mark.asyncio
async def test_still_running_is_reported():
    host = FakeHost({"output": "ready on :1420", "running": True})
    out = await terminal_tool.terminal(None, "pnpm dev", host=host)
    assert out.startswith("Still running in terminal eurus") and "ready on :1420" in out


@pytest.mark.asyncio
async def test_host_errors_reach_the_model():
    host = FakeHost(error=RuntimeError("busy: a process is running"))
    assert "busy" in await terminal_tool.terminal(None, "ls", host=host)


@pytest.mark.asyncio
async def test_browser_commands_keep_the_terminal_cwd():
    host = FakeHost({"output": "ok", "running": False})
    await terminal_tool.terminal(None, "playwright-cli goto https://a.b", host=host)
    sent = host.calls[0][1]["command"]
    assert sent == f"(cd {terminal_tool.BROWSER_DIR} && playwright-cli goto https://a.b)"


@pytest.mark.asyncio
async def test_without_host_runs_locally(monkeypatch):
    seen = {}

    async def fake_shell(command, timeout, cwd=None):
        seen.update(command=command, timeout=timeout)
        return 0, "hola\n"

    monkeypatch.setattr(terminal_tool, "_shell", fake_shell)
    host = FakeHost(error=ConnectionError("terminal host did not start"))
    assert await terminal_tool.terminal(None, "echo hola", host=host) == "Exit 0:\nhola"
    assert seen == {"command": "echo hola", "timeout": terminal_tool.TIMEOUT}


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["rm -rf /tmp/x", "sudo ls"])
async def test_no_fixed_blocklist(command):
    host = FakeHost({"output": "done", "running": False})
    assert await terminal_tool.terminal(None, command, host=host) == "done"


@pytest.mark.asyncio
async def test_open_read_close_list():
    host = FakeHost({"created": True, "output": "line", "running": False, "terminals": []})
    assert '"eurus:tauri"' in await terminal_tool.terminal_open("tauri", "~/x", "pnpm dev", host)
    assert host.calls[-1] == ("open", {"id": "eurus:tauri", "cwd": "~/x", "command": "pnpm dev"})
    assert "line" in await terminal_tool.terminal_read("eurus:tauri", 10, host)
    assert await terminal_tool.terminal_close("eurus:tauri", host) == "Closed eurus:tauri."
    assert await terminal_tool.terminal_list(host) == "[]"


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        (
            "playwright-cli open https://a.b",
            f"playwright-cli open --headed --profile={PROFILE} https://a.b",
        ),
        ("playwright-cli open --headed x", "playwright-cli open --headed x"),
        ("playwright-cli goto https://a.b", "playwright-cli goto https://a.b"),
        (
            "playwright-cli open x | head -3",
            f"playwright-cli open --headed --profile={PROFILE} x | head -3",
        ),
    ],
)
def test_open_always_gets_a_real_window(command, expected):
    assert terminal_tool._browser_command(command) == expected
