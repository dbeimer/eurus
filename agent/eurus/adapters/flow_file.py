"""``FLOW.md`` on disk: its YAML frontmatter ↔ the plain map ``application/flows`` validates
(the application layer is stdlib only)."""

from __future__ import annotations

from typing import Any

import yaml

from eurus.application import flows as F


def parse(text: str, tools: set[str] | None = None) -> tuple[F.Flow | None, list[str]]:
    """Read a ``FLOW.md``: the flow and its errors as ``campo: problema``."""
    parts = F.split_frontmatter(text)
    if parts is None:
        return None, ["frontmatter: falta el bloque YAML entre '---'"]
    try:
        data = yaml.safe_load(parts[0])
    except yaml.YAMLError as exc:
        return None, [f"frontmatter: YAML inválido ({exc})"]
    return F.from_data(data, parts[1], tools)


class _Dumper(yaml.SafeDumper):
    pass


_Dumper.add_representer(
    str,
    lambda d, v: d.represent_scalar("tag:yaml.org,2002:str", v, style="|" if "\n" in v else None),
)


def dump(data: dict[str, Any], guide: str = "") -> str:
    """``FLOW.md`` text from the frontmatter map and the guide (the window saves this way).
    ponytail: YAML comments in the file are lost on a window save."""
    head = yaml.dump(data, Dumper=_Dumper, sort_keys=False, allow_unicode=True)
    return f"---\n{head}---\n\n{guide.strip()}\n"


def frontmatter(text: str) -> dict[str, Any] | None:
    """The raw frontmatter map, even for an invalid flow; None if it does not parse."""
    parts = F.split_frontmatter(text)
    try:
        data = yaml.safe_load(parts[0]) if parts else None
    except yaml.YAMLError:
        return None
    return data if isinstance(data, dict) else None
