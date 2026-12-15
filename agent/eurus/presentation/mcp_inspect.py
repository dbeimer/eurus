"""Read-only terminal browser for configured MCP servers and their tools."""

import asyncio
import json

from eurus.bootstrap.mcp import diagnose
from eurus.config.settings import ConfigurationError, settings_from_dict


def _select(prompt: str, count: int) -> int:
    while True:
        value = input(prompt).strip()
        if value == "0":
            return 0
        if value.isascii() and value.isdecimal() and 1 <= int(value) <= count:
            return int(value)
        print(f"Elige un número del 1 al {count}, o 0 para volver.")


def _tools_menu(tools: list[dict]) -> None:
    if not tools:
        print("El servidor no publicó herramientas.")
        return
    while True:
        print(f"\nHerramientas disponibles ({len(tools)}):")
        for index, tool in enumerate(tools, 1):
            print(f"{index}. {tool['name']}")
        print("0. Volver a servidores")
        selected = _select("Herramienta para ver sus detalles: ", len(tools))
        if selected == 0:
            return
        tool = tools[selected - 1]
        print(f"\n{tool['name']}")
        print(tool.get("description") or "Sin descripción.")
        print("Esquema de argumentos:")
        print(json.dumps(tool["schema"], ensure_ascii=False, indent=2))


def inspect_servers(settings, server_id: str | None = None) -> int:
    servers = settings.mcp_servers
    if server_id is not None and not any(server.id == server_id for server in servers):
        print("MCP: servidor desconocido. Usa el menú para ver los identificadores disponibles.")
        return 2
    print("\nRevisar servidores MCP")
    print("La revisión descubre herramientas; no las ejecuta ni guarda cambios.")
    if not servers:
        print("No hay servidores MCP configurados. Agrega entradas en mcp.servers.")
        return 0
    code = 0
    try:
        while True:
            if server_id is None:
                print("\nSelecciona un MCP para conectar y consultar sus herramientas.")
                print("Los desactivados se conectan solo durante esta revisión.")
                for index, server in enumerate(servers, 1):
                    state = "habilitado" if server.enabled else "desactivado"
                    print(f"{index}. {server.id} · {server.transport} · {state}")
                print("0. Salir")
                selected = _select("Servidor: ", len(servers))
                if selected == 0:
                    return code
                server = servers[selected - 1]
            else:
                server = next(server for server in servers if server.id == server_id)
                server_id = None
            entry = settings.data["mcp"]["servers"][server.id]
            print(f"\nServidor: {server.id} · Transporte: {server.transport}")
            print(
                f"Límites: conexión {server.connect_timeout_seconds:g}s · "
                f"llamada {server.call_timeout_seconds:g}s"
            )
            if not server.enabled:
                print("Desactivado en configuración; se conectará solo para esta revisión.")
            references = (
                entry.get("env_from", {})
                if server.transport == "stdio"
                else (entry.get("headers_from_env", {}))
            )
            if references:
                print("Variables de entorno requeridas: " + ", ".join(references.values()))
            try:
                # Resolve credentials only for the selected server, including disabled entries.
                selected_settings = settings_from_dict(
                    {"mcp": {"servers": {server.id: dict(entry, enabled=True)}}}
                )
            except ConfigurationError as exc:
                print(str(exc))
                code = max(code, 2)
                continue
            print("Conectando y descubriendo herramientas…")
            status, report = asyncio.run(
                diagnose(
                    selected_settings,
                    action="test",
                    server_id=server.id,
                )
            )
            code = max(code, status)
            result = report["servers"][0]
            if status:
                print(
                    f"MCP {server.id}: {result['status']}. Revisa el servidor y sus credenciales."
                )
                continue
            print("Conexión correcta. Recursos de la prueba cerrados.")
            _tools_menu(result["tools"])
    except (EOFError, KeyboardInterrupt):
        print("\nRevisión finalizada.")
        return code
