from __future__ import annotations

from functools import partial
from pathlib import Path

from eurus.adapters.memory_index import PIECE_CHARS, DatedText, Sources, pieces, stamp_of
from eurus.adapters.observability.logging import logger
from eurus.adapters.task_file import GENERAL, TaskFiles
from eurus.application import vault
from eurus.application.tasks import EVERY_HEADING, START, parts
from eurus.tools.markdown_docs import parse_frontmatter


class NoteFiles:
    def __init__(self, projects_dir: Path) -> None:
        self.projects_dir = Path(projects_dir)
        self.vault = vault.vault_of(self.projects_dir)
        self.root = self.vault or self.projects_dir
        self.graph = vault.NoteGraph({})
        self._links: dict[str, tuple[str, list[str]]] = {}

    def text(self, rel: str) -> str:
        try:
            return (self.root / rel).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            logger.warning("Note not read | {}", exc)
            return ""

    def sources(self) -> Sources:
        found = vault.scan(self.root, self.projects_dir)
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
        names = [str(v) for key in ("aliases", "tags") for v in _listed(meta.get(key))]
        for heading, text in parts(f"{' '.join(names)}\n{body}", *EVERY_HEADING).items():
            where = title if heading == START else f"{title} › {heading}"[: PIECE_CHARS // 2]
            out += [(at, f"{where}\n{p}") for p in pieces(text, PIECE_CHARS - len(where) - 1)]
        return out

    def section(self, rel: str, heading: str) -> str | None:
        wanted = vault.fold(heading)
        found = parts(self.text(rel), *EVERY_HEADING)
        return next((text for name, text in found.items() if vault.fold(name) == wanted), None)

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
            folder = vault.new_note_folder(self.root) if self.vault else self.root / GENERAL
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{name}.md"
        with path.open("x", encoding="utf-8") as file:
            file.write(content.strip() + "\n")
        if project:
            cards.add_material(project, f"[[{name}]]")
        return path


def _listed(value) -> list:
    return value if isinstance(value, list) else [value] if value else []
