from unittest.mock import AsyncMock

import pytest
import yaml

from eurus.presentation import mcp_cli, mcp_inspect


def configuration(tmp_path, servers):
    path = tmp_path / "mcp.yaml"
    path.write_text(yaml.safe_dump({"mcp": {"servers": servers}}, sort_keys=False))
    return ["--config", str(path)]


def inputs(monkeypatch, answers):
    answers = iter(answers)
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))


def report(*, status="ready", tools=None):
    return (0 if status == "ready" else 1), {
        "servers": [
            {
                "id": "local",
                "status": status,
                "tools": tools
                if tools is not None
                else [
                    {
                        "name": "echo",
                        "description": "Return the supplied text.",
                        "schema": {
                            "type": "object",
                            "properties": {"text": {"type": "string"}},
                            "required": ["text"],
                        },
                    }
                ],
            }
        ]
    }


def test_default_menu_browses_disabled_server_without_saving_or_executing(
    tmp_path, monkeypatch, capsys
):
    args = configuration(
        tmp_path,
        {
            "local": {
                "transport": "stdio",
                "command": "python",
                "args": ["sentinel-secret"],
                "enabled": False,
                "env": {"TOKEN": "sentinel-secret"},
            }
        },
    )
    original = (tmp_path / "mcp.yaml").read_bytes()
    diagnose = AsyncMock(return_value=report())
    monkeypatch.setattr(mcp_inspect, "diagnose", diagnose)
    inputs(monkeypatch, ["bad", "9", "1", "1", "0", "0"])
    assert mcp_cli.main(args) == 0
    output = capsys.readouterr().out
    assert "local · stdio · desactivado" in output
    assert "Return the supplied text." in output
    assert '"required"' in output and '"text"' in output
    assert "sentinel-secret" not in output
    assert (tmp_path / "mcp.yaml").read_bytes() == original
    diagnose.assert_awaited_once()
    assert diagnose.call_args.kwargs == {"action": "test", "server_id": "local"}
    assert diagnose.call_args.args[0].mcp_servers[0].enabled


def test_unselected_missing_credentials_do_not_block_browsing(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("MCP_INSPECT_MISSING", raising=False)
    args = configuration(
        tmp_path,
        {
            "missing": {
                "transport": "sse",
                "url": "https://example.com/sse",
                "headers_from_env": {"Authorization": "MCP_INSPECT_MISSING"},
            },
            "local": {"transport": "stdio", "command": "python"},
        },
    )
    diagnose = AsyncMock(return_value=report(tools=[]))
    monkeypatch.setattr(mcp_inspect, "diagnose", diagnose)
    inputs(monkeypatch, ["1", "2", "0"])
    assert mcp_cli.main(args) == 2
    output = capsys.readouterr().out
    assert "falta variable MCP_INSPECT_MISSING" in output
    assert "El servidor no publicó herramientas" in output
    diagnose.assert_awaited_once()
    assert diagnose.call_args.kwargs["server_id"] == "local"


def test_direct_inspect_and_connection_failure_return_to_menu(tmp_path, monkeypatch, capsys):
    args = configuration(tmp_path, {"local": {"transport": "stdio", "command": "python"}})
    diagnose = AsyncMock(return_value=report(status="unavailable"))
    monkeypatch.setattr(mcp_inspect, "diagnose", diagnose)
    inputs(monkeypatch, ["0"])
    assert mcp_cli.main([*args, "inspect", "local"]) == 1
    assert "unavailable" in capsys.readouterr().out
    diagnose.assert_awaited_once()


@pytest.mark.parametrize("exception", [EOFError, KeyboardInterrupt])
def test_interactive_exit_is_clean(tmp_path, monkeypatch, capsys, exception):
    args = configuration(tmp_path, {"local": {"transport": "stdio", "command": "python"}})

    def stop(prompt):
        raise exception()

    monkeypatch.setattr("builtins.input", stop)
    assert mcp_cli.main(args) == 0
    assert "Revisión finalizada" in capsys.readouterr().out


def test_empty_configuration_and_unknown_server(tmp_path, capsys):
    args = configuration(tmp_path, {})
    assert mcp_cli.main(args) == 0
    assert "No hay servidores MCP" in capsys.readouterr().out
    assert mcp_cli.main([*args, "inspect", "missing"]) == 2
    assert "servidor desconocido" in capsys.readouterr().out
