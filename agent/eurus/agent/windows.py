"""The client's windows as Eurus sees them (add-window-layer D6): the snapshot each client
publishes in `eurus.state.windows`, the derived count per window type and the target of a tool
that acts on a window. Stdlib only, contract in docs/windows.md."""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass

logger = logging.getLogger(__name__)

ACTIONS = frozenset({"close", "focus", "resize", "move", "pin", "maximize"})


@dataclass(frozen=True)
class WindowType:
    type: str
    label: str
    context: str | None = None


@dataclass(frozen=True)
class Window:
    id: str
    type: str
    title: str
    actions: frozenset[str]
    pinned: bool
    maximized: bool


@dataclass(frozen=True)
class Snapshot:
    epoch: str
    rev: int
    active: str | None
    windows: tuple[Window, ...]


@dataclass(frozen=True)
class WindowDiff:
    opened: tuple[Window, ...]
    closed: tuple[Window, ...]
    active_before: str | None
    active_after: str | None


EMPTY = Snapshot("", 0, None, ())


def _parse(raw) -> Snapshot:
    """The D2 shape without jsonschema; raises ValueError on anything malformed."""
    data = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(data, Mapping) or data.get("v") != 1:
        raise ValueError("not a v1 snapshot")
    epoch, rev, active = data.get("epoch"), data.get("rev"), data.get("active")
    if not isinstance(epoch, str) or not epoch:
        raise ValueError("epoch")
    if not isinstance(rev, int) or isinstance(rev, bool) or rev < 1:
        raise ValueError("rev")
    if active is not None and not isinstance(active, str):
        raise ValueError("active")
    items = data.get("windows")
    if not isinstance(items, list):
        raise ValueError("windows")
    windows = []
    for item in items:
        if not isinstance(item, Mapping):
            raise ValueError("window")
        id_, type_, title = item.get("id"), item.get("type"), item.get("title")
        actions = item.get("actions")
        flags = item.get("pinned"), item.get("maximized")
        if not (isinstance(id_, str) and id_ and isinstance(type_, str) and isinstance(title, str)):
            raise ValueError("window id, type or title")
        if not isinstance(actions, list) or not all(isinstance(a, str) for a in actions):
            raise ValueError("window actions")
        if not all(isinstance(f, bool) for f in flags):
            raise ValueError("window pinned or maximized")
        windows.append(Window(id_, type_, title, frozenset(actions) & ACTIONS, *flags))
    return Snapshot(epoch, rev, active, tuple(windows))


def _diff(before: Snapshot, after: Snapshot) -> WindowDiff | None:
    old = {w.id: w for w in before.windows}
    new = {w.id: w for w in after.windows}
    opened = tuple(w for w in after.windows if w.id not in old)
    closed = tuple(w for w in before.windows if w.id not in new)
    if not opened and not closed and before.active == after.active:
        return None
    return WindowDiff(opened, closed, before.active, after.active)


class WindowState:
    """Snapshots per participant. The owner is the participant identity."""

    def __init__(self) -> None:
        self.types: dict[str, dict[str, WindowType]] = {}  # owner -> declared, in order
        self.snapshots: dict[str, Snapshot] = {}
        self._warned: set[tuple[str, str]] = set()

    def declare(self, owner: str, types: Mapping[str, WindowType]) -> None:
        self.types[owner] = dict(types)

    def declared(self, owner: str | None) -> bool:
        return bool(self.types.get(owner))

    def _warn(self, owner: str, key: str, message: str, *args) -> None:
        if (owner, key) not in self._warned:
            self._warned.add((owner, key))
            logger.warning(message, *args)

    def apply(self, owner: str, raw) -> WindowDiff | None:
        """Take a published snapshot: None when discarded or nothing opened, closed or
        changed focus. Same epoch needs a higher rev; another epoch replaces it."""
        try:
            snapshot = _parse(raw)
        except (ValueError, TypeError) as exc:
            epoch = raw.get("epoch") if isinstance(raw, Mapping) else None
            self._warn(owner, f"bad:{epoch}", "invalid window snapshot | owner=%s | %s", owner, exc)
            return None
        current = self.snapshots.get(owner, EMPTY)
        if snapshot.epoch == current.epoch and snapshot.rev <= current.rev:
            return None
        types = self.types.get(owner, {})
        kept = []
        for window in snapshot.windows:
            if window.type in types:
                kept.append(window)
            else:
                self._warn(owner, f"type:{window.type}", "undeclared window type | %s", window.type)
        ids = {w.id for w in kept}
        active = snapshot.active if snapshot.active in ids else None
        snapshot = Snapshot(snapshot.epoch, snapshot.rev, active, tuple(kept))
        self.snapshots[owner] = snapshot
        return _diff(current, snapshot)

    def forget(self, owner: str) -> WindowDiff | None:
        """The participant left: every window is closed."""
        self.types.pop(owner, None)
        return _diff(self.snapshots.pop(owner, EMPTY), EMPTY)

    def windows(self, owner: str) -> tuple[Window, ...]:
        return self.snapshots.get(owner, EMPTY).windows

    def counts(self, owner: str) -> dict[str, int]:
        """Open windows per declared type, 0 included."""
        counts = dict.fromkeys(self.types.get(owner, {}), 0)
        for window in self.windows(owner):
            counts[window.type] += 1
        return counts

    def resolve_target(
        self,
        owner: str,
        window_id: str | None,
        types: frozenset[str] | None,
        action: str | None,
    ) -> Window | str:
        """The window a tool acts on (D7), or the error code. `types` None means any."""
        snapshot = self.snapshots.get(owner, EMPTY)
        fits = [w for w in snapshot.windows if types is None or w.type in types]
        if window_id:
            window = next((w for w in fits if w.id == window_id), None)
            if window is None:
                return "unknown_window"
            if action is not None and action not in window.actions:
                return "action_not_allowed"
            return window
        active = next((w for w in fits if w.id == snapshot.active), None)
        if active is None and len(fits) == 1:
            active = fits[0]
        if active is None:
            return "window_required"
        if action is not None and action not in active.actions:
            return "action_not_allowed"
        return active
