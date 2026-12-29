"""Strict MCP configuration; resolved credentials never appear in representations."""

import json
import math
import os
import re
from dataclasses import dataclass, field, replace
from urllib.parse import urlsplit

from eurus.application.approvals import POLICIES
from eurus.config.paths import project_path


@dataclass(frozen=True)
class ServerConfig:
    id: str
    transport: str
    enabled: bool = True
    connect_timeout_seconds: float = 10
    call_timeout_seconds: float = 30
    command: str = field(default="", repr=False)
    args: tuple[str, ...] = field(default=(), repr=False)
    cwd: str | None = field(default=None, repr=False)
    env: dict[str, str] = field(default_factory=dict, repr=False)
    url: str = field(default="", repr=False)
    headers: dict[str, str] = field(default_factory=dict, repr=False)
    context: str | None = None  # tool context its tools belong to; None = always published
    disabled_tools: frozenset[str] = frozenset()  # server tools never published to the model
    # Tool calls made once, right after connecting (e.g. pick Cua Driver's cursor theme).
    init_calls: tuple[tuple[str, dict], ...] = ()
    # Arguments added to a call that omits them, for tools whose schema has them (e.g. Cua
    # Driver's `session`, so every action lands in the session that carries the cursor theme).
    default_arguments: dict = field(default_factory=dict)
    # App OAuth connection (its id in the app's settings): the access token comes from the app
    # by RPC on each use (docs/oauth.md). Only app servers have one.
    oauth: str | None = None
    # Whether its calls wait for the user's yes: `auto` = those that act for them.
    approval: str = "auto"


def parse_servers(block, *, resolve_env: bool = True) -> tuple[ServerConfig, ...]:
    def fail(key, message="configuración inválida"):
        raise ValueError(f"{key}: {message}")

    def mapping(value, key):
        if not isinstance(value, dict):
            fail(key, "se requiere un objeto")
        return value

    def string(value, key):
        if not isinstance(value, str) or not value.strip() or "\x00" in value:
            fail(key, "se requiere texto no vacío")
        return value

    block = mapping(block, "mcp")
    if block.keys() - {"servers"}:
        fail("mcp", "campo no admitido")
    entries = mapping(block.get("servers", {}), "mcp.servers")
    result = []
    for server_id, entry in entries.items():
        if not isinstance(server_id, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", server_id):
            fail("mcp.servers", "identificador inválido; usa letras minúsculas, números y _")
        key = f"mcp.servers.{server_id}"
        entry = mapping(entry, key)
        enabled = entry.get("enabled", True)
        if not isinstance(enabled, bool):
            fail(f"{key}.enabled", "se requiere un booleano")
        if "auth" in entry:
            fail(f"{key}.auth", "los servidores con OAuth se añaden en la app (Ajustes → MCP)")
        transport = entry.get("transport")
        if transport not in ("stdio", "streamable_http", "sse"):
            fail(f"{key}.transport", "usa stdio, streamable_http o sse")
        common = {
            "enabled",
            "transport",
            "connect_timeout_seconds",
            "call_timeout_seconds",
            "context",
            "disabled_tools",
            "init_calls",
            "default_arguments",
            "approval",
        }
        fields = (
            {"command", "args", "cwd", "env", "env_from"}
            if transport == "stdio"
            else {"url", "headers", "headers_from_env"}
        )
        if entry.keys() - common - fields:
            fail(key, "campo desconocido o incompatible con el transporte")
        times = {}
        for name, default in (("connect_timeout_seconds", 10), ("call_timeout_seconds", 30)):
            value = entry.get(name, default)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0
            ):
                fail(f"{key}.{name}", "se requiere un número finito positivo")
            times[name] = value
        values = {}
        literal, reference = (
            ("env", "env_from") if transport == "stdio" else ("headers", "headers_from_env")
        )
        literals = mapping(entry.get(literal, {}), f"{key}.{literal}")
        references = mapping(entry.get(reference, {}), f"{key}.{reference}")
        names = []
        for group, ref in ((literals, False), (references, True)):
            for name, value in group.items():
                pattern = (
                    r"[A-Za-z_][A-Za-z0-9_]*"
                    if transport == "stdio"
                    else (r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
                )
                if not isinstance(name, str) or not re.fullmatch(pattern, name):
                    fail(f"{key}.{literal}", "clave inválida")
                canonical = name if transport == "stdio" else name.lower()
                if canonical in names:
                    fail(f"{key}.{literal}", "clave duplicada")
                names.append(canonical)
                if not isinstance(value, str) or any(c in value for c in ("\x00", "\r", "\n")):
                    fail(f"{key}.{reference if ref else literal}", "se requiere texto válido")
                if ref:
                    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
                        fail(f"{key}.{reference}", "referencia de entorno inválida")
                    if enabled and resolve_env and value not in os.environ:
                        fail(f"{key}.{reference}", f"falta variable {value}")
                    if enabled and resolve_env:
                        resolved = os.environ[value]
                        if any(c in resolved for c in ("\x00", "\r", "\n")):
                            fail(f"{key}.{reference}", f"variable {value} inválida")
                        values[name] = resolved
                else:
                    values[name] = value
        kwargs = {}
        if "context" in entry:
            from eurus.agent.contexts import CONTEXT_NAMES  # stdlib-only module

            context = string(entry["context"], f"{key}.context")
            if context not in CONTEXT_NAMES:
                fail(f"{key}.context", f"contexto desconocido {context}")
            kwargs["context"] = context
        if "disabled_tools" in entry:
            names = entry["disabled_tools"]
            if not isinstance(names, list) or any(
                not isinstance(n, str) or not n.strip() for n in names
            ):
                fail(f"{key}.disabled_tools", "se requiere una lista de nombres de herramienta")
            kwargs["disabled_tools"] = frozenset(names)
        if "init_calls" in entry:
            calls = entry["init_calls"]
            if not isinstance(calls, list) or any(
                not isinstance(c, dict)
                or c.keys() - {"tool", "arguments"}
                or not isinstance(c.get("tool"), str)
                or not isinstance(c.get("arguments", {}), dict)
                for c in calls
            ):
                fail(f"{key}.init_calls", "se requiere una lista de {tool, arguments}")
            kwargs["init_calls"] = tuple((c["tool"], c.get("arguments", {})) for c in calls)
        if "default_arguments" in entry:
            kwargs["default_arguments"] = dict(
                mapping(entry["default_arguments"], f"{key}.default_arguments")
            )
        if "approval" in entry:
            if entry["approval"] not in POLICIES:
                fail(f"{key}.approval", "usa auto, always o never")
            kwargs["approval"] = entry["approval"]
        if transport == "stdio":
            kwargs["command"] = string(entry.get("command"), f"{key}.command")
            args = entry.get("args", [])
            if not isinstance(args, list) or any(
                not isinstance(arg, str) or "\x00" in arg for arg in args
            ):
                fail(f"{key}.args", "se requiere una lista de textos")
            kwargs["args"] = tuple(args)
            if "cwd" in entry:
                kwargs["cwd"] = str(project_path(string(entry["cwd"], f"{key}.cwd")))
            kwargs["env"] = values
        else:
            url = string(entry.get("url"), f"{key}.url")
            try:
                parsed = urlsplit(url)
                valid = parsed.scheme in ("http", "https") and parsed.hostname and parsed.port != 0
                valid = valid and not (
                    parsed.username or parsed.password or parsed.query or parsed.fragment
                )
            except ValueError:
                valid = False
            if not valid or any(c.isspace() for c in url):
                fail(f"{key}.url", "usa HTTP(S) sin credenciales, query ni fragmento")
            kwargs.update(url=url, headers=values)
        result.append(ServerConfig(server_id, transport, enabled, **times, **kwargs))
    return tuple(result)


def client_server_id(raw) -> str:
    """The id a desktop-client server gets in the session (`mcp_<id>_<tool>` names)."""
    server_id = re.sub(r"[^a-z0-9_]", "_", str(raw).lower())
    return server_id if re.fullmatch(r"[a-z].*", server_id) else "c_" + server_id


def servers_from_client(metadata: str | None) -> tuple[ServerConfig, ...]:
    """MCP servers the desktop client selected, sent as `mcpServers` in the room metadata.

    Each entry is validated on its own with `parse_servers`; invalid ones are dropped.
    """
    try:
        entries = json.loads(metadata or "{}").get("mcpServers", [])
    except (ValueError, AttributeError):
        return ()
    result = []
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict) or entry.get("disabled") or "id" not in entry:
            continue
        server_id = client_server_id(entry["id"])
        if entry.get("type") == "http":
            spec = {
                "transport": "streamable_http",
                "url": entry.get("url"),
                "headers": entry.get("headers", {}),
            }
        else:
            spec = {
                "transport": "stdio",
                "command": entry.get("command"),
                "args": entry.get("args", []),
                "env": entry.get("env", {}),
            }
        spec["connect_timeout_seconds"] = 60
        for name in ("init_calls", "default_arguments", "approval"):
            if name in entry:
                spec[name] = entry[name]
        try:
            (config,) = parse_servers({"servers": {server_id: spec}})
        except ValueError:
            continue
        if spec["transport"] != "stdio" and entry.get("auth") == "oauth":
            config = replace(config, oauth=str(entry["id"]))
        result.append(config)
    return tuple(result)
