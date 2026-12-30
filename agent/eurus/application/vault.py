from __future__ import annotations

import json
import os
import posixpath
import re
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from functools import lru_cache
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

from loguru import logger

from eurus.application import capability_index

OBSIDIAN = ".obsidian"
CARD_FILE = "PROJECT.md"
TASKS_DIR = "tareas"
DONE_FILE = "hechas.md"
MAX_NOTE_BYTES = 1_000_000
MACOS_NOT_DOWNLOADED = 0x40000000

fold = lru_cache(maxsize=100_000)(capability_index.fold)


def is_vault(folder: Path) -> bool:
    return (folder / OBSIDIAN).is_dir()


def vault_of(folder: Path) -> Path | None:
    return next((p for p in (folder, *folder.parents) if is_vault(p)), None)


def card_file(projects_dir: Path, name: str) -> Path:
    classic, named = projects_dir / name / CARD_FILE, projects_dir / name / f"{name}.md"
    if classic.exists():
        return classic
    if named.exists():
        return named if _is_card(named) else classic
    return named if vault_of(projects_dir) else classic


def card_names(projects_dir: Path) -> list[str]:
    folders = sorted(p.name for p in projects_dir.glob("[!.]*") if p.is_dir())
    return [name for name in folders if card_file(projects_dir, name).exists()]


def _is_card(path: Path) -> bool:
    front = path.read_text(encoding="utf-8", errors="replace").split("---", 2)
    return len(front) == 3 and not front[0] and re.search(r"^tipo:", front[1], re.M) is not None


def obsidian_settings(root: Path, file: str) -> dict:
    try:
        data = json.loads((root / OBSIDIAN / file).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _excluded(root: Path) -> Callable[[str], bool]:
    filters = obsidian_settings(root, "app.json").get("userIgnoreFilters") or []
    templates = str(obsidian_settings(root, "templates.json").get("folder") or "").strip("/")
    prefixes, patterns = [f"{templates}/"] if templates else [], []
    for value in filters:
        if not (len(value) > 2 and value.startswith("/") and value.endswith("/")):
            prefixes.append(value.lstrip("/"))
            continue
        try:
            patterns.append(re.compile(value[1:-1], re.I))
        except re.error as exc:
            logger.warning("Notes not read | unknown Obsidian exclusion {!r}: {}", value, exc)
            return lambda rel: True
    return lambda rel: rel.startswith(tuple(prefixes)) or any(p.search(rel) for p in patterns)


def scan(root: Path, projects_dir: Path, within: Path | None = None) -> dict[str, os.stat_result]:
    """The notes of `root`, by their path in it; with `within`, only those of that folder."""
    excluded, found = _excluded(root), {}
    for folder, dirs, files in os.walk(within or root):
        here = Path(folder)
        of_card = here.parent == projects_dir
        dirs[:] = [d for d in dirs if d[0] != "." and not (of_card and d == TASKS_DIR)]
        for name in files:
            if name[0] == "." or not name.endswith(".md") or name.endswith(".excalidraw.md"):
                continue
            path = here / name
            rel = path.relative_to(root).as_posix()
            if (of_card and name == DONE_FILE) or excluded(rel) or not path.is_file():
                continue
            stat = path.stat()
            online_only = getattr(stat, "st_flags", 0) & MACOS_NOT_DOWNLOADED
            if stat.st_size <= MAX_NOTE_BYTES and not online_only:
                found[rel] = stat
    return dict(sorted(found.items()))


def new_note_folder(root: Path) -> Path:
    app = obsidian_settings(root, "app.json")
    chosen = root / str(app.get("newFileFolderPath") or "").strip("/")
    inside = chosen.resolve().is_relative_to(root.resolve())
    return chosen if app.get("newFileLocation") == "folder" and inside else root


def file_name(title: str) -> str:
    clean = re.sub(r'[\\/:*?"<>|#^\[\]\x00-\x1f]+', " ", unicodedata.normalize("NFC", title))
    return " ".join(clean.split())[:120].strip(" .")


def note_title(rel: str) -> str:
    path = PurePosixPath(rel)
    return path.parent.name if path.name == CARD_FILE else path.stem


_WIKI_LINK = re.compile(r"\[\[([^\[\]|#\n]+)[^\[\]\n]*\]\]")
_MARKDOWN_LINK = re.compile(r"\]\((?:<([^>\n]+)>|([^)\s]+))[^)\n]*\)")


def links(text: str) -> list[str]:
    wiki = [m[1].rstrip("\\").strip() for m in _WIKI_LINK.finditer(text)]
    plain = [unquote((m[1] or m[2]).split("#")[0]) for m in _MARKDOWN_LINK.finditer(text)]
    local = [target for target in plain if target.endswith(".md") and "://" not in target]
    return list(dict.fromkeys(filter(None, wiki + local)))


class NoteGraph:
    def __init__(self, targets: Mapping[str, Iterable[str]]) -> None:
        self._by_path = {fold(rel): rel for rel in targets}
        self._by_name: dict[str, list[str]] = defaultdict(list)
        for rel in sorted(targets, key=lambda r: (r.count("/"), r)):
            for name in {PurePosixPath(rel).stem, note_title(rel)}:
                self._by_name[fold(name)].append(rel)
        self._linked: dict[str, dict[str, None]] = defaultdict(dict)
        for rel, written in targets.items():
            for target in written:
                found = self.resolve(target, rel)
                if found and found != rel:
                    self._linked[rel][found] = self._linked[found][rel] = None

    def resolve(self, target: str, source: str = "") -> str | None:
        target = target.strip().removesuffix(".md")
        here = posixpath.dirname(source)
        for path in (target, posixpath.normpath(posixpath.join(here, target))):
            if found := self._by_path.get(fold(f"{path}.md")):
                return found
        named = self._by_name.get(fold(posixpath.basename(target)), [])
        if "/" in target:
            named = [rel for rel in named if fold(rel).endswith(fold(f"/{target}.md"))]
        beside = [rel for rel in named if posixpath.dirname(rel) == here]
        return next(iter(beside or named), None)

    def neighbours(self, rel: str) -> list[str]:
        return list(self._linked.get(rel, ()))

    def named(self, name: str) -> list[str]:
        return self._by_name.get(fold(name), [])
