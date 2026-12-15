"""Specs: what the desktop Specs window shows, read on demand with the `specs_focus` tool.

The window owns the listing (it runs the openspec CLI itself) and exposes it to Eurus as the
client tools `client_specs_list` / `client_specs_view`. Eurus only tracks the window's focus,
published as the participant attribute `eurus.state.specs`. See docs/specs.md.
"""

from __future__ import annotations


def focus_line(focus: dict | None) -> str | None:
    """The one-line `Foco en specs` the `specs_focus` tool returns, from `eurus.state.specs`."""
    if not focus or not focus.get("root"):
        return None
    target = focus.get("change") or focus.get("spec")
    if not target:
        return f"Foco en specs: proyecto {focus.get('project') or focus['root']} (sin selección)"
    where = "/".join(str(focus.get(k) or "?") for k in ("project", "tree")) + f"/{target}"
    line = f"Foco en specs: {where} · {focus.get('artifact') or '?'}"
    if isinstance(focus.get("total"), int):
        line += f" · {focus.get('done', 0)}/{focus['total']} ({focus.get('status') or '?'})"
    return line
