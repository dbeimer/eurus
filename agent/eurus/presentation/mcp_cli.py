"""Explicit MCP diagnostics, without a console, LLM or audio session."""

import argparse
import asyncio
import json

from eurus.config.paths import CONFIG_PATH
from eurus.config.settings import ConfigurationError, load_settings


def _invalid_constant(value):
    raise ValueError("non-JSON number")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="eurus mcp")
    parser.add_argument("--config", default=str(CONFIG_PATH), help="Archivo YAML de configuración")
    actions = parser.add_subparsers(dest="action")
    inspect = actions.add_parser("inspect", help="Revisar servidores y herramientas con un menú")
    inspect.add_argument("server_id", nargs="?")
    test = actions.add_parser("test", help="Negociar y descubrir sin ejecutar herramientas")
    test.add_argument("server_id", nargs="?")
    call = actions.add_parser("call", help="Ejecutar explícitamente una sola herramienta")
    call.add_argument("server_id")
    call.add_argument("tool_name")
    call.add_argument("--arguments", required=True, help="Objeto JSON según el esquema remoto")
    args = parser.parse_args(argv)
    from eurus.adapters.mcp.manager import MCPUsageError
    from eurus.bootstrap.mcp import diagnose

    try:
        if args.action in (None, "inspect"):
            from eurus.presentation.mcp_inspect import inspect_servers

            settings = load_settings(args.config, environment=True, resolve_mcp_env=False)
            return inspect_servers(settings, getattr(args, "server_id", None))
        arguments = None
        if args.action == "call":
            try:
                arguments = json.loads(args.arguments, parse_constant=_invalid_constant)
                if not isinstance(arguments, dict):
                    raise ValueError()
            except (ValueError, TypeError):
                raise ConfigurationError("arguments: se requiere un objeto JSON válido") from None
        settings = load_settings(args.config, environment=True)
        code, output = asyncio.run(
            diagnose(
                settings,
                action=args.action,
                server_id=args.server_id,
                tool_name=getattr(args, "tool_name", None),
                arguments=arguments,
            )
        )
    except (ConfigurationError, MCPUsageError) as exc:
        code, output = 2, {"error": str(exc)}
    except KeyboardInterrupt:
        code, output = 1, {"error": "MCP: operación cancelada"}
    except Exception:
        code, output = 1, {"error": "MCP: fallo interno de diagnóstico"}
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return code
