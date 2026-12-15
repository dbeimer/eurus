"""Client overrides: a nested map of only the changed keys, layered over `config.yaml`.

`config.yaml` is hand-written and commented, so it is never rewritten (design D1); the client
writes this file instead and `load_settings` merges the two.
"""

import os
from copy import deepcopy
from typing import Any

import yaml

from eurus.config.paths import PROJECT_DIR

OVERRIDES_PATH = PROJECT_DIR / "storage/config.overrides.yaml"
HINT = "borra storage/config.overrides.yaml para volver a config.yaml"


def load_overrides(path=None) -> dict:
    """The saved overrides, `{}` when the file does not exist."""
    from eurus.config.settings import ConfigurationError

    path = OVERRIDES_PATH if path is None else path
    if not path.exists():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        # Parser exceptions can include the source line, including credentials.
        raise ConfigurationError(f"config.overrides: YAML inválido; {HINT}") from None
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ConfigurationError(f"config.overrides: se requiere un objeto YAML; {HINT}")
    return data


def merge(base: dict, overrides: dict) -> dict:
    """Maps merge by key; lists and scalars are replaced."""
    result = deepcopy(base)
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge(result[key], value)
        else:
            result[key] = deepcopy(value)
    return result


def set_override(overrides: dict, path: str, value: Any) -> dict:
    """A copy of `overrides` with `path` set; `None` removes it and any section left empty."""
    result = deepcopy(overrides)
    *parents, leaf = path.split(".")
    node = result
    if value is None:
        trail = []
        for key in parents:
            if not isinstance(node.get(key), dict):
                return result
            trail.append((node, key))
            node = node[key]
        node.pop(leaf, None)
        for parent, key in reversed(trail):  # prune sections emptied by the removal
            if not parent[key]:
                del parent[key]
        return result
    for key in parents:
        if not isinstance(node.get(key), dict):
            node[key] = {}
        node = node[key]
    node[leaf] = deepcopy(value)
    return result


def lookup(data: dict, path: str, default: Any = None) -> Any:
    node: Any = data
    for key in path.split("."):
        if not isinstance(node, dict) or key not in node:
            return default
        node = node[key]
    return node


def write_overrides(overrides: dict, path=None) -> None:
    """Atomic write (temporary file + `os.replace`); an empty map removes the file."""
    path = OVERRIDES_PATH if path is None else path
    if not overrides:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(yaml.safe_dump(overrides, allow_unicode=True, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)
