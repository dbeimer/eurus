"""Groups the user makes of Eurus' tools in the client («Contexto en vivo», right bar).

A group is a name and its tools; a tool is in one group at most. Every change is appended to
`TOOL_GROUPS_LOG_PATH` (the record of what moved where). Switching a whole group goes through
the agent's `set_tools`; the groups themselves change nothing of what is published.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from loguru import logger

from eurus.config import paths


def load() -> list[dict]:
    try:
        groups = json.loads(paths.TOOL_GROUPS_PATH.read_text())
    except (OSError, ValueError):
        return []
    return [g for g in groups if isinstance(g, dict) and g.get("name")]


def _record(change: dict) -> None:
    entry = {"at": datetime.now(UTC).isoformat(), **change}
    with paths.TOOL_GROUPS_LOG_PATH.open("a") as log:
        log.write(json.dumps(entry, ensure_ascii=False) + "\n")


def apply(change: dict) -> tuple[list[dict], bool]:
    """One change: `create` (group), `rename` (group, to), `delete` (group; its tools go back
    ungrouped), `move` (tool, group; no group = ungrouped, `index` = place in it). Returns the
    groups and whether it applied."""
    groups = load()
    by_name = {g["name"]: g for g in groups}
    op = change.get("op")
    group = str(change.get("group") or "").strip()
    tool = str(change.get("tool") or "")
    if op == "create" and group and group not in by_name:
        groups.append({"name": group, "tools": []})
    elif op == "rename" and group in by_name and (to := str(change.get("to") or "").strip()):
        if to in by_name and to != group:
            return groups, False
        by_name[group]["name"] = to
    elif op == "delete" and group in by_name:
        groups.remove(by_name[group])
    elif op == "move" and tool and (group in by_name or not group):
        for g in groups:
            if tool in g["tools"]:
                g["tools"].remove(tool)
        if group:
            tools = by_name[group]["tools"]
            index = change.get("index")
            tools.insert(index if isinstance(index, int) else len(tools), tool)
    else:
        return groups, False
    try:
        paths.TOOL_GROUPS_PATH.parent.mkdir(parents=True, exist_ok=True)
        paths.TOOL_GROUPS_PATH.write_text(json.dumps(groups, ensure_ascii=False, indent=1))
        _record(change)
    except OSError as exc:
        logger.warning("Tool groups not saved | {}", exc)
        return load(), False
    return groups, True


def history(limit: int = 50) -> list[dict]:
    """The last changes, newest last."""
    try:
        lines = paths.TOOL_GROUPS_LOG_PATH.read_text().splitlines()[-limit:]
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out
