"""Eurus manages its MCP servers through the desktop client's `client_mcp` (and `_add`) tools.

The servers live in the app's settings; `config.yaml` is a read-only source. This hook runs
around those tools (add-agent-mcp-management design D2-D3): it refuses actions on the agent's
own servers, then applies the client's answer to the running session.
"""

from __future__ import annotations

import json

from loguru import logger

from eurus.config.mcp import client_server_id, servers_from_client

PREFIX = "client_mcp_"
TOOL = "client_mcp"  # one tool with `action` (every action but add); older clients: one per action
READONLY = "Ese servidor está en la configuración del agente; se cambia a mano en config.yaml."


class McpManageHook:
    def __init__(self, runtime, agent_ids):
        self.runtime = runtime
        self.agent_ids = frozenset(agent_ids)  # every id in config.yaml, enabled or not

    def handles(self, name: str) -> bool:
        return name == TOOL or name.startswith(PREFIX)

    @staticmethod
    def _action(name: str, arguments: dict) -> str:
        return str(arguments.get("action") or "") if name == TOOL else name.removeprefix(PREFIX)

    async def _event(self, action: str, server: str, origin: str, code: str) -> None:
        state = getattr(self.runtime, "state", None)
        bus = getattr(self.runtime, "bus", None)
        if bus is None:
            return
        await bus.emit(
            "TOOL_MCP",
            {"server": server, "stage": "manage", "action": action, "origin": origin, "code": code},
            conversation_id=getattr(state, "conversation_id", None),
        )

    async def before(self, name: str, arguments: dict) -> dict | str:
        """The arguments to send, or the reply when the client must not be called."""
        action = self._action(name, arguments)
        raw_id = arguments.get("id")
        if action in ("remove", "enable", "disable", "connect") and raw_id is not None:
            if client_server_id(raw_id) in self.agent_ids or raw_id in self.agent_ids:
                await self._event(action, str(raw_id), "agent", "readonly")
                return json.dumps({"ok": False, "code": "readonly", "error": READONLY})
        if action == "add":
            return {**arguments, "agentIds": sorted(self.agent_ids)}
        return arguments

    async def after(self, name: str, arguments: dict, raw: str, call) -> str:
        """Apply `apply` from the client's reply to the session; `call(method, payload)` reaches
        the client again (to undo an activation that does not connect)."""
        action = self._action(name, arguments)
        try:
            data = json.loads(raw)
        except ValueError:
            return raw
        if not isinstance(data, dict):
            return raw
        apply = data.pop("apply", None)
        if not isinstance(apply, dict):  # another client version: nothing to apply
            apply = {}
        mcp = getattr(self.runtime, "mcp", None)
        server = str(arguments.get("id") or "")
        if mcp is not None and isinstance(apply.get("add"), dict):
            configs = servers_from_client(json.dumps({"mcpServers": [apply["add"]]}))
            status = await mcp.add_server(configs[0]) if configs else "invalid"
            if status != "ready":
                if configs and status != "needs_auth":  # kept: `oauthChanged` connects it later
                    await mcp.remove_server(configs[0].id)
                # A timeout may be passing: the settings keep it and the next session retries.
                # Only a server that cannot work is switched off again.
                # Nor one that only needs its OAuth sign-in: the user connects it in Ajustes.
                if status not in ("timeout", "needs_auth"):
                    try:
                        await call("mcpDisable", {"id": server})
                    except Exception as exc:  # the settings keep it; the next session retries
                        logger.warning("MCP manage | undo failed | {} | {}", server, exc)
                data = {"ok": False, "code": status, "error": (
                    "Falta iniciar sesión: usa la acción connect o «Conectar» en Ajustes → MCP."
                    if status == "needs_auth" else f"El servidor no conectó ({status})."
                )}  # fmt: skip
            await self.refresh()
        elif mcp is not None and apply.get("remove"):
            await mcp.remove_server(client_server_id(apply["remove"]))
            await self.refresh()
        if action == "list":
            data["servers"] = self._listing(data.get("servers") or [])
        code = data.get("code") or ("ok" if data.get("ok") else "error")
        await self._event(action, server, "app", str(code))
        return json.dumps(data, ensure_ascii=False)

    async def refresh(self) -> None:
        """Republish tools through the agent's single path (`rebuild`)."""
        agent = getattr(self.runtime, "agent", None)
        mcp = getattr(self.runtime, "mcp", None)
        if agent is None or mcp is None:
            return
        agent.mcp_tools = list(mcp.tools)
        await agent.rebuild()

    def _listing(self, app_servers: list) -> list:
        """The app's servers plus config.yaml's, each with origin, session status and tools."""
        mcp = getattr(self.runtime, "mcp", None)
        status = getattr(mcp, "status", {}) if mcp is not None else {}
        catalog = getattr(mcp, "catalog", {}) if mcp is not None else {}

        def session(server_id: str) -> dict:
            if server_id in (getattr(mcp, "direct", None) or {}):
                return {"session": "ready", "tools": "yours directly (your own MCP server)"}
            tools = sum(1 for key in catalog if key[0] == server_id)
            return {"session": status.get(server_id, "off"), "tools": tools}

        out = [{"id": i, "origin": "agent", **session(i)} for i in sorted(self.agent_ids)]
        for entry in app_servers:
            if isinstance(entry, dict) and entry.get("id") is not None:
                sid = client_server_id(entry["id"])
                out.append({**entry, "origin": "app", **session(sid)})
        return out
