from __future__ import annotations

import os
import re
import stat as modes
from collections.abc import Callable
from functools import partial
from pathlib import Path, PurePosixPath

import yaml

from eurus.adapters.memory_index import PIECE_CHARS, DatedText, Sources, pieces, stamp_of
from eurus.adapters.observability.logging import logger
from eurus.adapters.task_file import GENERAL, TaskFiles
from eurus.application import vault
from eurus.application.files import write_atomic
from eurus.application.tasks import EVERY_HEADING, START, parts
from eurus.config.paths import project_path
from eurus.tools.markdown_docs import parse_frontmatter

_FRONT = re.compile(r"---[ \t]*\r?\n((?:.*\n)*?)---[ \t]*(?:\r?\n|\Z)")
# The property with the lines that belong to it: indented, of a list, or blank.
_ALIASES = re.compile(r"^aliases[ \t]*:.*\n(?:(?:[ \t]+.*|-.*|\r?)\n)*", re.M)


class NoteFiles:
    """The notes to look up: those of the projects and, if `enabled`, the rest of the vault. The
    vault is the `chosen` one or, without a choice, the one that has the projects."""

    def __init__(self, projects_dir: Path, chosen: str = "", enabled: bool = True) -> None:
        self.projects_dir = Path(projects_dir)
        self.enabled, self.chosen = enabled, bool(chosen)
        self._home = vault.vault_of(self.projects_dir)
        picked = project_path(chosen) if chosen else self._home
        self.found = picked if picked and vault.is_vault(picked) else None
        self.vault = self.found if enabled else None
        self.root = self.vault or self._home or self.projects_dir
        self.graph = vault.NoteGraph({})
        self._links: dict[str, tuple[str, list[str]]] = {}

    def text(self, rel: str) -> str:
        try:
            return (self.root / rel).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            logger.warning("Note not read | {}", exc)
            return ""

    def _scan(self) -> dict[str, os.stat_result]:
        """Each note once. Those of projects outside the vault go by their absolute path."""
        found = vault.scan(self.vault, self.projects_dir) if self.vault else {}
        if self.vault and self.projects_dir.is_relative_to(self.vault):
            return found
        base = self._home or self.projects_dir
        for rel, stat in vault.scan(base, self.projects_dir, self.projects_dir).items():
            path = base / rel
            if not (self.vault and path.is_relative_to(self.vault)):
                found[rel if base == self.root else str(path)] = stat
        return found

    def sources(self) -> Sources:
        found = self._scan()
        stamps = {rel: stamp_of(stat) for rel, stat in found.items()}
        if stamps != {rel: stamp for rel, (stamp, _) in self._links.items()}:
            known = self._links
            self._links = {
                rel: known[rel]
                if rel in known and known[rel][0] == stamp
                else (stamp, vault.links(self.text(rel)))
                for rel, stamp in stamps.items()
            }
            self.graph = vault.NoteGraph({rel: to for rel, (_, to) in self._links.items()})
        return {
            rel: (stamps[rel], partial(self._sections, rel, stat.st_mtime))
            for rel, stat in found.items()
        }

    def _sections(self, rel: str, at: float) -> list[DatedText]:
        meta, body = parse_frontmatter(self.text(rel), "Note")
        title, out = vault.note_title(rel), []
        for heading, text in parts(f"{_names(meta)}\n{body}", *EVERY_HEADING).items():
            where = title if heading == START else f"{title} › {heading}"[: PIECE_CHARS // 2]
            out += [(at, f"{where}\n{p}") for p in pieces(text, PIECE_CHARS - len(where) - 1)]
        return out

    def section(self, rel: str, heading: str) -> str | None:
        found = self.named_section(rel, heading)
        return found[1] if found else None

    def named_section(self, rel: str, heading: str) -> tuple[str, str] | None:
        """(the heading as the note writes it, its text)."""
        wanted = vault.fold(heading)
        found = parts(self.text(rel), *EVERY_HEADING)
        return next((item for item in found.items() if vault.fold(item[0]) == wanted), None)

    def headings(self, rel: str) -> set[str]:
        return set(parts(self.text(rel), *EVERY_HEADING))

    def body(self, rel: str) -> str:
        """The note without its frontmatter."""
        return parse_frontmatter(self.text(rel), "Note")[1].strip()

    def names(self, rel: str) -> str:
        """Its aliases and tags, as the index writes them above its first section."""
        return _names(parse_frontmatter(self.text(rel), "Note")[0])

    def create(self, title: str, content: str, project: str | None) -> Path:
        name = vault.file_name(title)
        if not name:
            raise ValueError(title)
        self.sources()
        if same := self.graph.named(name):
            raise FileExistsError(same[0])
        cards = TaskFiles(self.projects_dir)
        if project:
            folder = cards.card(project).parent
        else:
            folder = vault.new_note_folder(self.root) if self.vault else self.projects_dir / GENERAL
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{name}.md"
        with path.open("x", encoding="utf-8") as file:
            file.write(content.strip() + "\n")
        if project:
            cards.add_material(project, f"[[{name}]]")
        return path

    def matching(self, name: str) -> list[str]:
        """The notes a path or a title may stand for: several, if the title is repeated."""
        known = self.sources()
        name = name.strip().removeprefix("[[").removesuffix("]]")
        if name in known:
            return [name]
        end = vault.fold(f"/{name.removesuffix('.md')}.md")
        named = self.graph.named(PurePosixPath(name.removesuffix(".md")).name)
        return [rel for rel in named if vault.fold(f"/{rel}").endswith(end)]

    def is_card(self, rel: str) -> bool:
        path = self.root / rel
        folder = path.parent
        return folder.parent == self.projects_dir and path == vault.card_file(
            self.projects_dir, folder.name
        )

    def add_aliases(self, rel: str, new: list[str]) -> Callable[[], bool]:
        """Adds them to the properties of the note and changes nothing else. Returns how to undo
        it, which says False, and writes nothing, if the note was edited meanwhile. ValueError:
        why it was not written."""
        path = self.root / rel
        if rel not in self._links or path.is_symlink():
            raise ValueError("it is not one of the notes Eurus reads")
        for name in new:
            if others := [other for other in self.graph.named(name) if other != rel]:
                raise ValueError(f"«{name}» is the title of another note ({others[0]})")
            if vault.fold(name) == vault.fold(vault.note_title(rel)):
                raise ValueError(f"«{name}» is already its title")
        stat, before = path.stat(), path.read_bytes()
        after = with_aliases(before.decode("utf-8"), new).encode("utf-8")
        if path.read_bytes() != before:
            raise ValueError("it changed meanwhile")
        _put(path, after, stat)

        def undo() -> bool:
            if not path.exists() or path.read_bytes() != after:
                return False
            _put(path, before, stat)
            return True

        return undo


def _put(path: Path, data: bytes, stat: os.stat_result) -> None:
    """With the dates it had: an alias must not make an old note look like the newest one."""
    write_atomic(path, data.decode("utf-8"))
    os.chmod(path, modes.S_IMODE(stat.st_mode))
    created = getattr(stat, "st_birthtime", stat.st_mtime)
    os.utime(path, (created, created))  # macOS: an earlier date moves the creation one too
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))


def with_aliases(text: str, new: list[str]) -> str:
    """The note with `new` after the aliases it had, as a YAML list; the rest, as it was."""
    meta = parse_frontmatter(text, "Note")[0]
    old = _listed(meta.get("aliases"))
    seen = {vault.fold(str(name)) for name in old}
    for name in new:
        if vault.fold(name) in seen:
            raise ValueError(f"«{name}» is repeated")
        seen.add(vault.fold(name))
    invalid = ValueError("its properties are not valid YAML")
    front = _FRONT.match(text)
    if front is None:
        if text.startswith(("---", "\ufeff")):
            raise invalid
        end = "\r\n" if "\r\n" in text else "\n"
        out = f"---{end}{_block(new, end)}{end}---{end}{text}"
    else:
        found = list(_ALIASES.finditer(front[1]))
        if len(found) != ("aliases" in meta):
            raise invalid
        end = "\r\n" if front[0].split("\n", 1)[0].endswith("\r") else "\n"
        if not found:
            at = front.end(1)
            out = f"{text[:at]}{_block(new, end)}{end}{text[at:]}"
        else:
            block = found[0][0]
            kept = block.rstrip("\r\n")
            dash = re.match(r"aliases[ \t]*:[ \t]*(?:#.*)?\r?\n(?:\r?\n)*([ \t]*)- ", block)
            if dash:  # already a list: its lines stay as they are
                lines = [kept, *_items(new, dash[1])]
            else:
                lines = [_block(old + new, end)]
            start = front.start(1) + found[0].start()
            written = end.join(lines) + block[len(kept) :]
            out = text[:start] + written + text[start + len(block) :]
    if parse_frontmatter(out, "Note")[0] != {**meta, "aliases": old + new}:
        raise invalid
    return out


def _block(names: list, end: str) -> str:
    return end.join(["aliases:", *_items(names, "  ")])


def _items(names: list, indent: str) -> list[str]:
    dumped = yaml.safe_dump(names, allow_unicode=True, default_flow_style=False, width=float("inf"))
    return [f"{indent}{line}" for line in dumped.splitlines()]


def _names(meta: dict) -> str:
    return " ".join(str(v) for key in ("aliases", "tags") for v in _listed(meta.get(key)))


def _listed(value) -> list:
    return value if isinstance(value, list) else [value] if value else []
