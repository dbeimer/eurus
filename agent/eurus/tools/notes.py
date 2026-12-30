from __future__ import annotations

import sqlite3
from collections import Counter
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from eurus.adapters.memory_index import Hit, MemoryIndex
from eurus.adapters.note_files import NoteFiles
from eurus.adapters.observability.logging import logger
from eurus.application.vault import note_title
from eurus.config import paths

CANDIDATES = 24
MAX_SECTIONS_PER_NOTE = 2
MAX_LISTED = 20


class Notes:
    def __init__(
        self,
        projects_dir: Path | None = None,
        embedder_factory: Callable[[], object] | None = None,
        model: str = "",
        options: dict | None = None,
    ) -> None:
        self.projects_dir = projects_dir or paths.PROJECTS_DIR
        self._use(options or {})
        self.index = MemoryIndex(
            paths.NOTES_INDEX_PATH,
            lambda: self.files.sources(),  # `configure` changes them
            embedder_factory,
            model,
            rest_per_batch=1.0,
        )

    def _use(self, options: dict) -> None:
        self.files = NoteFiles(
            self.projects_dir, options.get("vault", ""), options.get("enabled", True)
        )

    async def configure(self, options: dict) -> None:
        """Another vault, or none, from now on: what is no longer read leaves the index."""
        self._use(options)
        await self.index_vault()

    async def index_vault(self) -> None:
        if not (self.files.vault or self.index.path.exists()):
            return
        try:
            embedding = await self.index.prepare()
        except (sqlite3.Error, OSError) as exc:
            logger.warning("Notes not indexed | {}", exc)
            return
        await embedding

    def status(self) -> dict:
        """For Ajustes → «Memoria». `vault`: the one there is, also with the notes off."""
        files, index = self.files, self.index.status()
        inside = files.found is not None and files.projects_dir.is_relative_to(files.found)
        return {
            "enabled": files.enabled,
            "vault": str(files.found or ""),
            "chosen": files.chosen,
            "projects": str(files.projects_dir),
            "projects_inside": inside,
            "indexing": index["state"] == "indexing",
            "indexed": index["sources"],
        }

    async def search(
        self, query: str, since: float | None, until: float | None, sections: int, linked: int
    ) -> tuple[list[Hit], list[Hit], bool]:
        hits, by_meaning = await self.index.search(query, since, until, CANDIDATES)
        best = _at_most(MAX_SECTIONS_PER_NOTE, hits)[:sections]
        shown = {hit.source for hit in best}
        around = {near for rel in shown for near in self.files.graph.neighbours(rel)} - shown
        if not around:
            return best, [], by_meaning
        near, _ = await self.index.search_indexed(query, since, until, CANDIDATES, around)
        return best, _at_most(1, near)[:linked], by_meaning

    async def found(
        self,
        query: str,
        since: float | None = None,
        until: float | None = None,
        sections: int = 5,
        linked: int = 2,
    ) -> tuple[str, bool]:
        best, near, by_meaning = await self.search(query, since, until, sections, linked)
        if not best:
            return "", by_meaning
        text = ["In the user's notes:", *map(_section, best)]
        if near:
            text += ["In notes linked with those:", *map(_section, near)]
        if missing := await self.index.pending():
            text.append(f"(Still indexing: {missing} sections are found only by their words.)")
        return "\n\n".join(text), by_meaning

    async def changed(self, since: float | None, until: float | None) -> str:
        found = (await self.index.sources_between(since, until))[:MAX_LISTED]
        if not found:
            return "No note changed in that period."
        return "\n".join(
            ["The user's notes, last changed first:", *(f"- {_name(*f)}" for f in found)]
        )

    def read(self, link: str) -> str:
        name, _, heading = link.strip("[] ").split("|")[0].partition("#")
        self.files.sources()
        rel = self.files.graph.resolve(name)
        if rel is None:
            return f"No note is called «{name}». Search it by what it says."
        text = self.files.section(rel, heading) if heading else self.files.text(rel)
        if text is None:
            return f"«{name}» has no heading «{heading}». Read the whole note."
        linked = [note_title(near) for near in self.files.graph.neighbours(rel)[:MAX_LISTED]]
        around = [f"Linked with: {', '.join(linked)}"] if linked else []
        return "\n\n".join([str(self.files.root / rel), *around, text])


def _at_most(count: int, hits: list[Hit]) -> list[Hit]:
    seen: Counter[str] = Counter()
    out = []
    for hit in hits:
        seen[hit.source] += 1
        if seen[hit.source] <= count:
            out.append(hit)
    return out


def _name(rel: str, at: float) -> str:
    return f"{datetime.fromtimestamp(at):%Y-%m-%d} · note «{note_title(rel)}» ({rel})"


def _section(hit: Hit) -> str:
    return f"[{_name(hit.source, hit.at)}]\n{hit.text}"
