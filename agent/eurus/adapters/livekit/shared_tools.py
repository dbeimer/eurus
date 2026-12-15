"""Tool Colector (add-shared-client-tools): which client tools the model sees.

Each participant's native tools reach the model only while it is the speaker (the participant
the session listens to); its `shared` tools reach other speakers that enabled them in their
`eurus.shared_enabled` attribute. Calls always go to the owner: the wrapped tools already
carry its identity. Eurus publishes the offer in its own `eurus.shared_tools` attribute.
"""

from __future__ import annotations

import base64
import gzip
import json
from dataclasses import dataclass, field

CATALOG_ATTRIBUTE = "eurus.shared_tools"
ENABLED_ATTRIBUTE = "eurus.shared_enabled"
# Same cut as the manifest: past it the document travels gzipped and base64-encoded.
ATTRIBUTE_LIMIT = 15 * 1024


@dataclass
class _Client:
    client_id: str
    native: list = field(default_factory=list)  # wrapped native tools
    shared: list[tuple[dict, object]] = field(default_factory=list)  # (catalog entry, tool)


class SharedCatalog:
    def __init__(self) -> None:
        self._clients: dict[str, _Client] = {}  # identity -> what it declared, join order
        self._enabled: dict[str, set[str]] = {}  # identity -> shared names it wants

    def offer(self, identity: str, client_id: str, native: list, shared: list[tuple[dict, object]]):
        """A (re)connected client: replaces whatever it declared before."""
        self._clients[identity] = _Client(client_id, list(native), list(shared))

    def withdraw(self, identity: str) -> None:
        """A client left: its tools leave; what it enabled is forgotten with it."""
        self._clients.pop(identity, None)
        self._enabled.pop(identity, None)

    def enable(self, identity: str, raw: str | None) -> str | None:
        """`eurus.shared_enabled` of `identity` → the names it enabled. Returns a warning when
        the document is unreadable (it then counts as an empty list)."""
        try:
            value = json.loads(raw) if raw else {"tools": []}
            names = value["tools"]
            if not isinstance(names, list):
                raise TypeError(names)
        except (ValueError, KeyError, TypeError):
            self._enabled[identity] = set()
            return f"unreadable {ENABLED_ATTRIBUTE}: {raw!r}"
        self._enabled[identity] = {str(n) for n in names}
        return None

    def speaker(self, linked: str | None) -> str | None:
        """The participant whose tools are native for the model: the linked one once it has
        declared tools, else the first that did (None with nobody)."""
        if linked in self._clients:
            return linked
        return next(iter(self._clients), None)

    def visible_for(self, linked: str | None) -> list:
        """Native tools of the speaker plus the shared tools of others it enabled. Without a
        known speaker (nobody linked yet), every client's native tools, as before sharing."""
        if linked not in self._clients:
            return [t for c in self._clients.values() for t in c.native]
        enabled = self._enabled.get(linked, set())
        out = list(self._clients[linked].native)
        for identity, client in self._clients.items():
            if identity != linked:
                out += [tool for entry, tool in client.shared if entry["name"] in enabled]
        return out

    def catalog(self) -> dict:
        return {"tools": [entry for client in self._clients.values() for entry, _ in client.shared]}

    def encoded(self) -> str:
        raw = json.dumps(self.catalog(), ensure_ascii=False, separators=(",", ":"))
        if len(raw.encode()) <= ATTRIBUTE_LIMIT:
            return raw
        return base64.b64encode(gzip.compress(raw.encode())).decode()


def catalog_entry(name: str, client_id: str, identity: str, entry: dict) -> dict:
    """What a client reads about one shared tool in `eurus.shared_tools`."""
    return {
        "name": name,
        "owner": client_id,
        "ownerIdentity": identity,
        "namespace": str(entry["namespace"]),
        "tool": str(entry["name"]),
        "description": str(entry["description"]).removeprefix(f"(cliente {client_id}) "),
    }
