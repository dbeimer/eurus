from __future__ import annotations

import os
from functools import partial
from pathlib import Path

from eurus.adapters.memory_index import PIECE_CHARS, DatedText, Sources, pieces, stamp_of
from eurus.adapters.observability.logging import logger
from eurus.adapters.task_file import GENERAL, TaskFiles
from eurus.application import vault
from eurus.application.tasks import EVERY_HEADING, START, parts
from eurus.config.paths import project_path
from eurus.tools.markdown_docs import parse_frontmatter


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


def _names(meta: dict) -> str:
    return " ".join(str(v) for key in ("aliases", "tags") for v in _listed(meta.get(key)))


def _listed(value) -> list:
    return value if isinstance(value, list) else [value] if value else []
