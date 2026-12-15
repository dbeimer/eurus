"""The app's «Agente» settings tab (add-tool-scripts D10b): the voice switches over RPC.

`settingsList` / `settingsSet` read and change the same registry as the `settings` tool, and
every change (voice or RPC) is published as the `eurus.settings` attribute, so the tab follows.
"""

from __future__ import annotations

import itertools
import json

from eurus.adapters.livekit.flow_rpc import _json_rpc
from eurus.application import settings_registry as registry

ATTRIBUTE = "eurus.settings"
_seq = itertools.count(1)  # the same change twice still fires the attribute


async def rpc_list(payload: dict) -> dict:
    return {"settings": registry.listing()}


async def rpc_set(payload: dict) -> dict:
    return await registry.set(str(payload.get("key", "")), payload.get("value"))


def register(participant, spawn) -> None:
    """`spawn` runs the attribute publish without blocking `set` (the runtime's task spawner)."""
    participant.register_rpc_method("settingsList", _json_rpc(rpc_list))
    participant.register_rpc_method("settingsSet", _json_rpc(rpc_set))

    def changed(key, value) -> None:
        # ponytail: a whole-snapshot attribute, not a data event; the tab re-reads `settingsList`.
        attrs = {ATTRIBUTE: json.dumps({"key": key, "value": value, "n": next(_seq)})}
        spawn(participant.set_attributes(attrs))

    registry.listeners[:] = [changed]  # one room per worker process
