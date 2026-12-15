import asyncio
import json
import os
import sys

import pytest
import yaml


async def run_cli(config, *arguments):
    env = dict(os.environ)
    for key in (
        "EURUS_OPENAI_API_KEY",
        "LIVEKIT_API_KEY",
        "LIVEKIT_API_SECRET",
        "EURUS_ELEVENLABS_API_KEY",
    ):
        env.pop(key, None)
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        "from eurus.cli import main; main()",
        "mcp",
        "--config",
        str(config),
        *arguments,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
    )
    stdout, stderr = await asyncio.wait_for(process.communicate(), 15)
    return process.returncode, stdout.decode(), stderr.decode()


@pytest.mark.asyncio
async def test_cli_documented_workflow_without_llm_or_audio(local_server, tmp_path):
    config, _, calls = local_server
    entry = {"transport": config.transport, "call_timeout_seconds": 1}
    if config.transport == "stdio":
        entry.update(command=config.command, args=list(config.args), env=config.env)
    else:
        entry["url"] = config.url
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump({"mcp": {"servers": {"local": entry}}}))
    code, out, err = await run_cli(path, "test")
    assert code == 0, (out, err)
    report = json.loads(out)
    assert report["servers"][0]["status"] == "ready"
    assert {t["name"] for t in report["servers"][0]["tools"]} == {
        "echo",
        "fail",
        "disconnect",
        "media",
    }
    assert not calls.exists()
    assert "sentinel-secret" not in out + err
    code, out, err = await run_cli(path, "call", "local", "echo", "--arguments", '{"text":"hola"}')
    assert code == 0, (out, err)
    assert json.loads(out)["result"]["structuredContent"] == {"echo": "hola"}
    assert calls.read_text().splitlines() == ["echo"]
    code, out, err = await run_cli(
        path, "call", "local", "fail", "--arguments", '{"text":"unused"}'
    )
    assert code == 1
    assert "remote_error" in out
    assert "sentinel-secret" not in out + err
    assert calls.read_text().splitlines() == ["echo", "fail"]
    for args in (
        ("call", "local", "echo", "--arguments", "[1]"),
        ("call", "local", "echo", "--arguments", "{"),
        ("call", "local", "echo", "--arguments", '{"text":3}'),
        ("call", "local", "echo", "--arguments", '{"text":NaN}'),
        ("call", "local", "missing", "--arguments", "{}"),
        ("test", "missing"),
    ):
        code, out, err = await run_cli(path, *args)
        assert code == 2, (out, err)
        assert "sentinel-secret" not in out + err
    assert calls.read_text().splitlines() == ["echo", "fail"]


@pytest.mark.asyncio
async def test_cli_selection_disabled_absent_and_connection_failure(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "mcp": {
                    "servers": {
                        "disabled": {"transport": "stdio", "command": "missing", "enabled": False},
                        "bad": {"transport": "stdio", "command": "/missing/server"},
                    }
                }
            }
        )
    )
    code, out, _ = await run_cli(path, "test", "disabled")
    assert code == 2 and "unknown_or_disabled_server" in out
    code, out, _ = await run_cli(path, "test")
    assert code == 1
    assert [s["id"] for s in json.loads(out)["servers"]] == ["bad"]
    path.write_text("{}")
    code, out, _ = await run_cli(path, "test")
    assert code == 0 and json.loads(out) == {"servers": []}
    path.write_text("mcp: SECRET")
    code, out, err = await run_cli(path, "test")
    assert code == 2 and "SECRET" not in out + err


def test_cli_does_not_compose_voice_or_read_credentials(monkeypatch, capsys):
    from eurus.config.settings import settings_from_dict
    from eurus.presentation import mcp_cli

    monkeypatch.setattr(mcp_cli, "load_settings", lambda *a, **kw: settings_from_dict({}))
    monkeypatch.setattr(
        "eurus.adapters.livekit.factory.create_session",
        lambda *a, **kw: pytest.fail("voice session"),
    )
    assert mcp_cli.main(["test"]) == 0
    assert json.loads(capsys.readouterr().out) == {"servers": []}
