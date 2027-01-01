from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
from collections.abc import Callable
from datetime import datetime
from itertools import count
from pathlib import Path
from typing import NamedTuple
from urllib.parse import quote

from eurus.adapters.memory_index import PIECE_CHARS, Hit, MemoryIndex
from eurus.adapters.note_files import NoteFiles
from eurus.adapters.observability.logging import logger
from eurus.application.capability_index import tokens
from eurus.application.vault import note_title, vault_of
from eurus.config import paths
from eurus.tools.skills_tool import user_turns

CANDIDATES = 24
MAX_SECTIONS_PER_NOTE = 2
MAX_LISTED = 20
# Of the sources of one reply: together they fit what a conversation saves of a call.
MAX_SOURCES, MAX_SOURCE_CHARS = 6, 2000
MAX_REFS = 500  # how many numbered sections are remembered, the newest ones
MAX_ALIASES = 3
RANKED = 100  # pieces among which the place of a note is looked for
MAX_RECHECKED = 20  # searches fixed before that are tried again after a new fix


class Asked(NamedTuple):
    """A search in the notes, without dates, and the notes it showed."""

    query: str
    sections: int
    linked: int
    shown: frozenset[str]


class Notes:
    def __init__(
        self,
        projects_dir: Path | None = None,
        embedder_factory: Callable[[], object] | None = None,
        model: str = "",
        options: dict | None = None,
    ) -> None:
        self.projects_dir = projects_dir or paths.PROJECTS_DIR
        self._numbers = count(1)  # never restarted: an old number must not name another text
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
        # number → (note, heading, text); no text: a note, or a section of it, read whole
        self._refs: dict[str, tuple[str, str, str | None]] = {}
        self._turn, self._asked = user_turns(), []  # the searches of this turn of the user
        self._last: Asked | None = None  # the last one of the turns before
        self._missed: dict[str, Asked] = {}  # note read whole → the search that did not show it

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
        if since is None and until is None:
            shown = frozenset(hit.source for hit in best + near)
            self._this_turn().append(Asked(query, sections, linked, shown))
        if not best:
            return "", by_meaning
        text = ["In the user's notes:", *map(self._section, best)]
        if near:
            text += ["In notes linked with those:", *map(self._section, near)]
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
        if not heading and (offer := self._offer(rel)):
            around.insert(0, offer)
        ref = self._number(rel, heading, None)
        return "\n\n".join([f"[{ref}] {self.files.root / rel}", *around, text])

    def _this_turn(self) -> list[Asked]:
        if self._turn != (now := user_turns()):
            if self._asked:
                self._last = self._asked[-1]
            self._turn, self._asked = now, []
        return self._asked

    def _offer(self, rel: str) -> str:
        """For a note that the searches of this turn did not show, and only once per note."""
        asked = self._this_turn()
        if not asked or any(rel in one.shown for one in asked) or self.files.is_card(rel):
            return ""
        path = str(self.files.root / rel)
        if any(done["note"] == path for done in _adjusted()):
            return ""
        self._missed[rel] = asked[0]  # the closest to what the user said
        return (
            f"(The search «{asked[0].query}» did not show this note. If your answer rests on it "
            "and the user did not name it, offer aliases for it as in «Looking back»: "
            f"action='alias', target='note', title='{rel}'.)"
        )

    async def add_aliases(self, title: str, content: str) -> str:
        """Writes them, searches again and leaves the note as it was if that did not help.
        Without `content`, the user said no: it is not offered again."""
        files = self.files
        found = files.matching(title)
        if len(found) != 1:
            which = f" Give the path of one: {', '.join(found[:MAX_LISTED])}." if found else ""
            return f"{len(found)} notes are called «{title}»; nothing was written.{which}"
        rel = found[0]
        path = str(files.root / rel)
        recent = [*self._this_turn(), *([self._last] if self._last else [])]
        asked = self._missed.get(rel) or next((a for a in recent if rel not in a.shown), None)
        names = [re.sub(r"^[-*]\s+", "", line.strip()) for line in content.splitlines()]
        names = [name for name in names if name]
        if not names:
            _log({"note": path, "query": asked.query if asked else "", "outcome": "declined"})
            self._missed.pop(rel, None)
            return "Noted: the note stays as it is and this is not offered again."
        if asked is None:
            return "Not written: no recent search missed that note. Search what the user asked."
        if len(names) > MAX_ALIASES:
            return f"Not written: {MAX_ALIASES} aliases at most."
        if not any(set(tokens(name)) & set(tokens(asked.query)) for name in names):
            return f"Not written: one alias must use the words of the search «{asked.query}»."
        before, shown = await self._place(asked, rel)
        if shown:
            return f"Not written: the search «{asked.query}» already shows that note."
        try:
            undo = files.add_aliases(rel, names)
        except (ValueError, OSError) as exc:
            return f"Not written: {exc}."
        try:
            after, shown = await self._place(asked, rel)
        except BaseException:  # also an interruption: no change is left without its check
            undo()
            raise
        outcome = "kept" if shown else "undone" if undo() else "edited"
        self._missed.pop(rel, None)
        _log(
            {
                "note": path,
                "query": asked.query,
                "sections": asked.sections,
                "linked": asked.linked,
                "aliases": names,
                "before": before,
                "after": after,
                "outcome": outcome,
            }
        )
        if outcome == "undone":
            return "The same search still does not show the note: it was left as it was. Say so."
        if outcome == "edited":
            return (
                "The same search still does not show the note, and it was edited meanwhile, so "
                "the aliases were left in it. Say so."
            )
        said = f"Aliases added: the search «{asked.query}» now shows «{note_title(rel)}»."
        if worse := await self._no_longer_shown(path):
            said += f" Tell the user that these, fixed before, do not show theirs: {worse}."
        return said

    async def _place(self, asked: Asked, rel: str) -> tuple[int | None, bool]:
        """(its place among all the notes, whether the same search shows it)."""
        best, near, _ = await self.search(asked.query, None, None, asked.sections, asked.linked)
        hits, _ = await self.index.search_indexed(asked.query, k=RANKED)
        order = list(dict.fromkeys(hit.source for hit in hits))
        place = order.index(rel) + 1 if rel in order else None
        return place, any(hit.source == rel for hit in best + near)

    async def _no_longer_shown(self, but: str) -> str:
        known = {str(self.files.root / rel): rel for rel in self.files.sources()}
        fixed = [d for d in _adjusted() if d["outcome"] == "kept" and d["note"] in known]
        out = []
        for done in [d for d in fixed if d["note"] != but][-MAX_RECHECKED:]:
            rel = known[done["note"]]
            asked = Asked(done["query"], done["sections"], done["linked"], frozenset())
            if not (await self._place(asked, rel))[1]:
                out.append(f"«{asked.query}» → «{note_title(rel)}»")
        return ", ".join(out)

    def _number(self, rel: str, heading: str, text: str | None) -> str:
        ref = f"n{next(self._numbers)}"
        self._refs[ref] = rel, heading, text
        if len(self._refs) > MAX_REFS:
            del self._refs[next(iter(self._refs))]
        return ref

    def _section(self, hit: Hit) -> str:
        """A piece found, under its number; what is kept leaves out what the index added."""
        where, _, text = hit.text.partition("\n")
        title = note_title(hit.source)
        cut = len(where) >= PIECE_CHARS // 2  # the index cut the heading: only the note opens
        heading = "" if cut or where == title else where.removeprefix(f"{title} › ")
        if where == title and (names := self.files.names(hit.source)):
            text = text.removeprefix(names).strip()
        ref = self._number(hit.source, heading, text)
        return f"[{ref} · {_name(hit.source, hit.at)}]\n{hit.text}"

    def sources(self, refs: list[str]) -> list[dict]:
        """What the numbers of a reply stand for (`n2`, or `n7#Heading` for a note read whole):
        `[{note, heading, text, link}]`. An unknown number is left out."""
        out: list[dict] = []
        for ref in refs:
            number, _, asked = ref.partition("#")
            if number.strip() not in self._refs:
                continue
            rel, heading, text = self._refs[number.strip()]
            if text is None:
                wanted = asked.strip() or heading
                found = self.files.named_section(rel, wanted) if wanted else None
                heading, text = found or ("", self.files.body(rel))
            if (base := re.sub(r" #\d+$", "", heading)) in self.files.headings(rel):
                heading = base  # a repeated heading: Obsidian opens the first one
            if len(text) > MAX_SOURCE_CHARS:
                text = text[: MAX_SOURCE_CHARS - 1] + "…"
            source = {"note": note_title(rel), "heading": heading, "text": text}
            source["link"] = _link(self.files.root / rel, heading)
            if source not in out:
                out.append(source)
        return out[:MAX_SOURCES]


def _adjusted() -> list[dict]:
    """What was done with each note that a search missed, oldest first."""
    try:
        lines = paths.NOTE_ALIASES_PATH.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except ValueError:  # cut while it was written: reading notes must not depend on it
            logger.warning("Line of {} not read", paths.NOTE_ALIASES_PATH)
    return out


def _log(done: dict) -> None:
    path = paths.NOTE_ALIASES_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    line = {"at": datetime.now().isoformat(timespec="seconds"), **done}
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(line, ensure_ascii=False) + "\n")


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


def _link(path: Path, heading: str) -> str:
    """The note in Obsidian, in a new tab; empty for one outside a vault."""
    vault = vault_of(path.parent)
    if not vault:
        return ""
    file = quote(path.relative_to(vault).as_posix().removesuffix(".md"), safe="")
    if heading:
        file += f"%23{quote(heading, safe='')}"
    return f"obsidian://open?vault={quote(vault.name, safe='')}&file={file}&paneType=tab"
