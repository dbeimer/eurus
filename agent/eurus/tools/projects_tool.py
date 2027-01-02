"""Project cards: one folder per project or personal goal (`<name>/PROJECT.md` and its own
resources beside it, like skills), plus `general.md` at the top, always loaded.

    ---
    name: mi-canal
    tipo: personal          # proyecto | personal
    estado: activo          # activo | pausado | cerrado
    description: Canal de divulgación sobre cognición
    aliases: [el canal]     # optional; `padre`, `ruta` (ruta only in tipo: proyecto)
    ---
    ## Ritmo
    ## Metas
    ## Contexto
    ## Tareas
    ## Materiales

Same parser, name rule and shape as skills (`markdown_docs`, add-active-project-context D0).
`build_projects_index()` feeds the prompt; `project_action()` is the tool's `list`, `create`
and `patch`; activation lives in the agent (it owns the prompt and the context registry).
"""

import json
import unicodedata
from pathlib import Path
from typing import NamedTuple

from eurus.adapters.observability.logging import logger
from eurus.application import event_types as ET
from eurus.application import tasks as task_lines
from eurus.application.events import emit
from eurus.application.vault import card_file, card_names
from eurus.config import paths
from eurus.tools.markdown_docs import parse_frontmatter, validate_name, write_document
from eurus.tools.recall_tool import offload

SECTIONS = ("Ritmo", "Metas", "Contexto", "Tareas", "Materiales")
TYPES = ("proyecto", "personal")
STATES = ("activo", "pausado", "cerrado")
GENERAL = "general"
REQUIRED = ("name", "tipo", "estado", "description")
OPTIONAL = ("aliases", "padre", "ruta")
MAX_CONTENT_CHARS = 20_000


class Card(NamedTuple):
    name: str
    meta: dict
    sections: dict[str, str]  # section title -> body (without the heading)
    path: Path


# ─── Reading ──────────────────────────────────────────────────────────────────


def _dir(projects_dir: Path | None) -> Path:
    return Path(projects_dir) if projects_dir is not None else paths.PROJECTS_DIR


def card_path(folder: Path, name: str) -> Path:
    """`general.md` at the top; any other card is in its own folder."""
    return folder / f"{GENERAL}.md" if name == GENERAL else card_file(folder, name)


def split_sections(body: str) -> dict[str, str]:
    """Bodies by `## ` heading; text before the first heading goes under `""`."""
    out: dict[str, list[str]] = {"": []}
    current = ""
    for line in body.splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            out.setdefault(current, [])
            continue
        out.setdefault(current, []).append(line)
    return {k: "\n".join(v).strip() for k, v in out.items() if "\n".join(v).strip()}


def render(meta: dict | None, sections: dict[str, str]) -> str:
    """The file text: frontmatter (if any) and every known section, known ones first."""
    import yaml

    parts = []
    if meta:
        front = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False).strip()
        parts.append(f"---\n{front}\n---\n")
    if sections.get(""):
        parts.append(sections[""] + "\n")
    order = [*SECTIONS, *(k for k in sections if k and k not in SECTIONS)]
    for title in order:
        body = sections.get(title, "").strip()
        parts.append(f"## {title}\n{body}\n" if body else f"## {title}\n")
    return "\n".join(parts).rstrip() + "\n"


def validate_meta(meta: dict, name: str) -> str | None:
    """None when the frontmatter is a valid card identity; otherwise the problem."""
    missing = [k for k in REQUIRED if k not in meta]
    if missing:
        return f"missing {', '.join(missing)}"
    if meta["name"] != name:
        return f"name {meta['name']!r} does not match the folder {name!r}"
    if meta["tipo"] not in TYPES:
        return f"tipo must be one of {', '.join(TYPES)}"
    if meta["estado"] not in STATES:
        return f"estado must be one of {', '.join(STATES)}"
    if "ruta" in meta and meta["tipo"] != "proyecto":
        return "ruta is only allowed in tipo: proyecto"
    aliases = meta.get("aliases") or []
    if not isinstance(aliases, list) or any(not isinstance(a, str) for a in aliases):
        return "aliases must be a list of strings"
    return None


def load_card(path: Path) -> Card | None:
    """A card, or None (with a warning) when its frontmatter is not a valid identity."""
    if not path.exists():
        return None
    name = path.parent.name  # the card's folder is its name
    meta, body = parse_frontmatter(path.read_text(encoding="utf-8"), "Project")
    error = validate_meta(meta, name)
    if error:
        logger.warning("Project card skipped | path={} error={}", path, error)
        return None
    return Card(name, meta, split_sections(body), path)


def iter_cards(projects_dir: Path | None = None) -> list[Card]:
    folder = _dir(projects_dir)
    cards = (load_card(card_file(folder, name)) for name in card_names(folder))
    return [card for card in cards if card is not None]


def project_folders(projects_dir: Path | None = None, active: bool = False) -> dict[str, str]:
    """Where each project is worked on, by its card's name: its `ruta`, or else the card's own
    folder. `active`: only the ones in progress."""
    return {
        c.name: str(Path(c.meta["ruta"]).expanduser() if c.meta.get("ruta") else c.path.parent)
        for c in iter_cards(projects_dir)
        if not active or c.meta["estado"] == "activo"
    }


def load_general(projects_dir: Path | None = None) -> dict[str, str]:
    """The sections of `general.md` (frontmatter, if any, is ignored); `{}` when absent."""
    path = card_path(_dir(projects_dir), GENERAL)
    if not path.exists():
        return {}
    _meta, body = parse_frontmatter(path.read_text(encoding="utf-8"), "Project")
    return split_sections(body)


def _fold(text: str) -> str:
    """Lowercase, no accents: how spoken names are compared."""
    text = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in text if not unicodedata.combining(c)).strip()


def find_card(name: str, projects_dir: Path | None = None) -> tuple[str, Card | list[str] | None]:
    """("ok", card) | ("ambiguous", [names]) | ("unknown", None), by name or alias."""
    cards = iter_cards(projects_dir)
    wanted = _fold(name)
    exact = [c for c in cards if _fold(c.name) == wanted]
    if len(exact) == 1:
        return "ok", exact[0]
    by_alias = [c for c in cards if any(_fold(a) == wanted for a in c.meta.get("aliases") or [])]
    if len(by_alias) == 1:
        return "ok", by_alias[0]
    if by_alias:
        return "ambiguous", [c.name for c in by_alias]
    return "unknown", None


# ─── Prompt ───────────────────────────────────────────────────────────────────


def build_projects_index(projects_dir: Path | None = None, *, closed: bool = False) -> str:
    """One line per card, like the skills index: `- name (tipo, estado): description`."""
    lines = []
    for card in iter_cards(projects_dir):
        if card.meta["estado"] == "cerrado" and not closed:
            continue
        m = card.meta
        line = f"- {card.name} ({m['tipo']}, {m['estado']}): {m['description']}"
        aliases = card.meta.get("aliases") or []
        if aliases:
            line += f" · alias: {', '.join(aliases)}"
        lines.append(line)
    return "\n".join(lines)


def render_sections(sections: dict[str, str]) -> str:
    return "\n\n".join(f"## {t}\n{sections[t]}" for t in SECTIONS if sections.get(t, "").strip())


def render_active(card: Card, cap: int) -> str:
    """Identity line and `Tareas` first, then the rest; cut at `cap` with a notice."""
    meta = card.meta
    head = f"{card.name} ({meta['tipo']}, {meta['estado']}): {meta['description']}"
    for key in ("ruta", "padre"):
        if meta.get(key):
            head += f"\n{key}: {meta[key]}"
    head += f"\nficha: {card.path}"  # the file itself, to show or edit it (content show)
    head += f"\ncarpeta: {card.path.parent}"  # its resources; base of relative links without ruta
    first = {"Tareas": card.sections.get("Tareas", "")}
    rest = {t: b for t, b in card.sections.items() if t != "Tareas"}
    text = "\n\n".join(p for p in (head, render_sections(first), render_sections(rest)) if p)
    if len(text) <= cap:
        return text
    notice = f"\n[… recortado a {cap} chars]"
    return text[: cap - len(notice)].rstrip() + notice


# ─── Writing ──────────────────────────────────────────────────────────────────


def _error(code: str, **extra) -> str:
    return json.dumps({"ok": False, "code": code, **extra}, ensure_ascii=False)


def _ok(**data) -> str:
    return json.dumps({"ok": True, **data}, ensure_ascii=False)


async def project_action(
    action: str,
    name: str = "",
    section: str = "",
    content: str = "",
    field: str = "",
    value: str = "",
    *,
    projects_dir: Path | None = None,
) -> str:
    """`list`, `create` and `patch`; the agent handles `activate` / `deactivate`."""
    folder = _dir(projects_dir)
    if action == "list":
        index = build_projects_index(folder, closed=True)
        return offload(index or "No project cards yet. Create one with action='create'.")
    if action == "create":
        return await _create(folder, name, field, value, content)
    if action == "patch":
        return await _patch(folder, name, section, content, field, value)
    return _error("unknown_action", accepts=["list", "activate", "deactivate", "create", "patch"])


def _names(folder: Path) -> list[str]:
    return [c.name for c in iter_cards(folder)]


async def _create(folder: Path, name: str, tipo: str, estado: str, description: str) -> str:
    """`field` carries `tipo`, `value` carries `estado`, `content` the description."""
    error = validate_name(name, "Project")
    if error or name == GENERAL or card_path(folder, name).exists():
        return _error("invalid_name", name=name, reason=error or "already exists")
    meta = {"name": name, "tipo": tipo, "estado": estado or "activo", "description": description}
    error = validate_meta(meta, name)
    if error or not description.strip():
        return _error("invalid_value", reason=error or "description is required")
    try:
        write_document(card_path(folder, name), render(meta, {}))
    except OSError as exc:
        return _error("io_error", path=str(folder), reason=str(exc))
    await emit(ET.PROJECT_UPDATED, {"name": name, "action": "create"})
    logger.info("project create | name={}", name)
    return _ok(name=name, path=str(card_path(folder, name)))


def _lost_tasks(sections: dict[str, str], content: str) -> list[str]:
    """Ids of the tasks a rewrite of `Tareas` would drop (their folder and sessions hang on
    them): those go through the task tool."""

    def ids(body: str) -> set:
        found = task_lines.read_tasks(body, section=None)
        return {t.meta["id"] for t in found if t.meta.get("id")}

    return sorted(ids(sections.get(task_lines.SECTION, "")) - ids(content))


async def _patch(
    folder: Path, name: str, section: str, content: str, field: str, value: str
) -> str:
    path = card_path(folder, name)
    if name == GENERAL:
        meta, sections = None, load_general(folder)
    else:
        card = load_card(path)
        if card is None:
            return _error("unknown_project", name=name, available=_names(folder))
        meta, sections = dict(card.meta), dict(card.sections)
    if section:
        if section not in SECTIONS:
            return _error("unknown_section", section=section, accepts=list(SECTIONS))
        if len(content) > MAX_CONTENT_CHARS:
            return _error("invalid_value", reason=f"section over {MAX_CONTENT_CHARS} chars")
        if section == task_lines.SECTION and (lost := _lost_tasks(sections, content)):
            return _error("use_task_tool", lost=lost, reason="these tasks would disappear")
        sections[section] = content.strip()
        what = {"section": section}
    elif field:
        if meta is None:
            return _error("invalid_value", reason="general has no frontmatter")
        if field == "name" or field not in (*REQUIRED, *OPTIONAL):
            return _error(
                "invalid_value",
                reason=f"field must be one of {sorted(set(REQUIRED + OPTIONAL) - {'name'})}",
            )
        new = dict(meta)
        if field == "aliases":
            new[field] = [a.strip() for a in value.split(",") if a.strip()]
        elif value.strip():
            new[field] = value.strip()
        else:
            new.pop(field, None)
        error = validate_meta(new, name)
        if error:
            return _error("invalid_value", field=field, reason=error)
        meta, what = new, {"field": field}
    else:
        return _error(
            "invalid_value", reason="give a section (with content) or a field (with value)"
        )
    try:
        write_document(path, render(meta, sections))
    except OSError as exc:
        return _error("io_error", path=str(path), reason=str(exc))
    await emit(ET.PROJECT_UPDATED, {"name": name, "action": "patch", **what})
    logger.info("project patch | name={} {}", name, what)
    return _ok(name=name, **what, estado=(meta or {}).get("estado"))
