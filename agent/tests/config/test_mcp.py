import pytest

from eurus.config.settings import ConfigurationError, load_settings, settings_from_dict


def settings(entry):
    return settings_from_dict({"mcp": {"servers": {"local": entry}}})


def test_absent_disabled_and_environment(monkeypatch):
    assert settings_from_dict({}).mcp_servers == ()
    monkeypatch.delenv("EURUS_MCP_TOKEN", raising=False)
    entry = {"transport": "stdio", "command": "python", "env_from": {"TOKEN": "EURUS_MCP_TOKEN"}}
    disabled = settings(dict(entry, enabled=False)).mcp_servers[0]
    assert not disabled.enabled and disabled.env == {}
    with pytest.raises(ConfigurationError, match="local.env_from: falta variable EURUS_MCP_TOKEN"):
        settings(entry)
    monkeypatch.setenv("EURUS_MCP_TOKEN", "sentinel-secret")
    server = settings(entry).mcp_servers[0]
    assert server.env == {"TOKEN": "sentinel-secret"}
    assert "sentinel-secret" not in repr(server)
    assert server.connect_timeout_seconds == 10 and server.call_timeout_seconds == 30


@pytest.mark.parametrize(
    "patch",
    [
        {"enabled": 1},
        {"transport": "SECRET"},
        {"url": "SECRET"},
        {"command": None},
        {"args": "SECRET"},
        {"args": [1]},
        {"cwd": 1},
        {"env": []},
        {"env": {"TOKEN": 1}},
        {"env_from": {"TOKEN": "SECRET!"}},
        {"env": {"TOKEN": "literal"}, "env_from": {"TOKEN": "REF"}},
        {"connect_timeout_seconds": 0},
        {"call_timeout_seconds": True},
        {"call_timeout_seconds": float("inf")},
        {"call_timeout_seconds": float("nan")},
        {"unexpected": "SECRET"},
    ],
)
def test_invalid_entry_has_safe_error(patch):
    with pytest.raises(ConfigurationError) as error:
        settings({"transport": "stdio", "command": "python", **patch})
    assert "SECRET" not in str(error.value)
    assert "mcp.servers.local" in str(error.value)


@pytest.mark.parametrize(
    "url",
    [
        "ftp://host",
        "https://user:SECRET@host",
        "https://host/?token=SECRET",
        "https://host/#SECRET",
        "https://host:bad",
        "https://",
        "https://host/ space",
    ],
)
def test_invalid_http_urls(url):
    with pytest.raises(ConfigurationError) as error:
        settings({"transport": "streamable_http", "url": url})
    assert "SECRET" not in str(error.value)


def test_headers_references_and_collisions(monkeypatch):
    monkeypatch.setenv("MCP_AUTH", "Bearer sentinel")
    entry = {
        "transport": "sse",
        "url": "https://host/sse",
        "headers_from_env": {"Authorization": "MCP_AUTH"},
    }
    assert settings(entry).mcp_servers[0].headers == {"Authorization": "Bearer sentinel"}
    with pytest.raises(ConfigurationError, match="duplicada"):
        settings(dict(entry, headers={"authorization": "literal"}))


@pytest.mark.parametrize(
    "block", [None, [], {"servers": []}, {"servers": {"BAD!": {}}}, {"unknown": {}}]
)
def test_invalid_block(block):
    with pytest.raises(ConfigurationError):
        settings_from_dict({"mcp": block})


def test_duplicate_yaml_keys_are_rejected_without_source(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("mcp:\n  servers:\n    local: SECRET\n    local: SECRET\n")
    with pytest.raises(ConfigurationError, match="duplicada") as error:
        load_settings(path)
    assert "SECRET" not in str(error.value)


def test_shipped_examples_validate_without_credentials(monkeypatch):
    for name in ("MCP_LOCAL_TOKEN", "MCP_HTTP_AUTHORIZATION", "MCP_SSE_AUTHORIZATION"):
        monkeypatch.delenv(name, raising=False)
    servers = [s for s in load_settings().mcp_servers if s.id.endswith("_example")]
    assert {s.transport for s in servers} == {"stdio", "streamable_http", "sse"}
    assert all(not s.enabled for s in servers)


def test_inspection_defers_environment_resolution_but_retains_validation(monkeypatch):
    monkeypatch.delenv("MCP_INSPECT_MISSING", raising=False)
    data = {
        "mcp": {
            "servers": {
                "remote": {
                    "transport": "sse",
                    "url": "https://example.com/sse",
                    "headers_from_env": {"Authorization": "MCP_INSPECT_MISSING"},
                }
            }
        }
    }
    server = settings_from_dict(data, resolve_mcp_env=False).mcp_servers[0]
    assert server.enabled and not server.headers
    with pytest.raises(ConfigurationError, match="falta variable MCP_INSPECT_MISSING"):
        settings_from_dict(data)
    data["mcp"]["servers"]["remote"]["call_timeout_seconds"] = 0
    with pytest.raises(ConfigurationError, match="call_timeout_seconds"):
        settings_from_dict(data, resolve_mcp_env=False)


def test_context_is_optional_and_must_name_a_known_context():
    base = {"transport": "stdio", "command": "python"}
    assert settings(base).mcp_servers[0].context is None
    assert settings(dict(base, context="code")).mcp_servers[0].context == "code"
    with pytest.raises(
        ConfigurationError, match="mcp.servers.local.context: contexto desconocido fotos"
    ):
        settings(dict(base, context="fotos"))


def test_disabled_tools_is_a_list_of_names():
    base = {"transport": "stdio", "command": "python"}
    assert settings(base).mcp_servers[0].disabled_tools == frozenset()
    got = settings(dict(base, disabled_tools=["ax_exec"])).mcp_servers[0].disabled_tools
    assert got == frozenset({"ax_exec"})
    with pytest.raises(ConfigurationError, match="disabled_tools"):
        settings(dict(base, disabled_tools="ax_exec"))
