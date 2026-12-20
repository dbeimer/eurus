import json

from eurus.config.mcp import servers_from_client


def test_client_metadata_servers_are_validated_individually():
    metadata = json.dumps(
        {
            "mcpServers": [
                {"id": "apple-notifier", "command": "npx", "args": ["-y", "x"], "env": {"A": "1"}},
                {"id": "remote", "type": "http", "url": "https://example.com/mcp"},
                {"id": "off", "command": "npx", "disabled": True},
                {"id": "broken", "type": "http", "url": "not a url"},
                {"id": "9lives", "command": "uvx"},
            ]
        }
    )
    servers = servers_from_client(metadata)
    assert [s.id for s in servers] == ["apple_notifier", "remote", "c_9lives"]
    assert servers[0].transport == "stdio" and servers[0].args == ("-y", "x")
    assert servers[0].env == {"A": "1"} and servers[0].connect_timeout_seconds == 60
    assert servers[1].transport == "streamable_http"


def test_missing_or_malformed_metadata_yields_no_servers():
    assert servers_from_client(None) == ()
    assert servers_from_client("") == ()
    assert servers_from_client("{not json") == ()
    assert servers_from_client(json.dumps({"mcpServers": "nope"})) == ()


def test_client_init_calls_pass_through_and_bad_ones_drop_the_server():
    call = {"tool": "start_session", "arguments": {"cursor_theme": {"theme_id": "t"}}}
    metadata = json.dumps(
        {
            "mcpServers": [
                {
                    "id": "cua",
                    "command": "cua-driver",
                    "args": ["mcp"],
                    "init_calls": [call],
                    "default_arguments": {"session": "eurus"},
                },
                {"id": "bad", "command": "x", "init_calls": [{"tool": 3}]},
            ]
        }
    )
    servers = servers_from_client(metadata)
    assert [s.id for s in servers] == ["cua"]
    assert servers[0].init_calls == (("start_session", call["arguments"]),)
    assert servers[0].default_arguments == {"session": "eurus"}
