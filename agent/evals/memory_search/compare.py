"""`memory_search` with Eurus' index and with cognee, over the invented texts of corpus.json.

    uv run python evals/memory_search/compare.py            # both; spends cents of Claude Haiku
    uv run python evals/memory_search/compare.py --only-index

Counts a question when the text handed to the model has the answer. See docs/cognee.md."""

from __future__ import annotations

import argparse
import asyncio
import json
import resource
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path

from eurus.adapters import embeddings
from eurus.adapters.memory_index import MemoryIndex
from eurus.application import context_files
from eurus.config import paths
from eurus.config.settings import load_settings, tool_search_options
from eurus.tools import memory_tool
from eurus.tools.memory_search_tool import memory_search, open_cognee, open_index
from eurus.tools.notes import Notes

CORPUS = json.loads(Path(__file__).with_name("corpus.json").read_text(encoding="utf-8"))
DOLLARS_PER_TOKEN = {"input": 0.10e-6, "output": 0.50e-6}
SAID_BY = ("user", "assistant")
MORE = {"memory": 8, "sections": 5, "linked": 2}


def write_corpus(folder: Path) -> Path:
    for name in ("MEMORY_INDEX_PATH", "NOTES_INDEX_PATH", "COGNEE_DIR"):
        setattr(paths, name, folder / "storage" / getattr(paths, name).name)
    memory_tool.MEMORY_DIR = folder / "memory"
    memory_tool.MEMORY_DIR.mkdir()
    for entry in CORPUS["archive"]:
        memory_tool._append("archive", entry)
    context_files.configure(folder / "conversations", 8192, len(CORPUS["conversations"]), 20)
    context_files.DIR.mkdir()
    for number, saved in enumerate(CORPUS["conversations"]):
        at = datetime.fromisoformat(saved["day"])
        name = f"{at:%Y%m%d}-{number:06}"
        said = [(role, text) for turn in saved["said"] for role, text in zip(SAID_BY, turn)]
        log = "".join(
            json.dumps({"role": role, "text": text, "at": at.timestamp()}) + "\n"
            for role, text in said
        )
        (context_files.DIR / f"{name}.jsonl").write_text(log, encoding="utf-8")
        (context_files.DIR / f"{name}.md").write_text(
            f"# Conversación {name}\n\n## Título\n{saved['title']}\n", encoding="utf-8"
        )
    vault = folder / "vault"
    (vault / ".obsidian").mkdir(parents=True)
    for name, text in CORPUS["vault"].items():
        note = vault / name
        note.parent.mkdir(parents=True, exist_ok=True)
        note.write_text(text, encoding="utf-8")
    return vault


async def with_more(index: MemoryIndex, notes: Notes, query: str) -> str:
    hits, _ = await index.search(query, k=MORE["memory"])
    in_notes, _ = await notes.found(query, None, None, MORE["sections"], MORE["linked"])
    return "\n\n".join([*(hit.text for hit in hits), in_notes])


async def measure(name: str, search: Callable[[str], Awaitable[str]]) -> None:
    def flat(text: str) -> str:
        return " ".join(text.lower().split())

    found, asked, took, chars = Counter(), Counter(), [], 0
    for question in CORPUS["questions"]:
        start = time.perf_counter()
        answer = await search(question["question"])
        took.append((time.perf_counter() - start) * 1000)
        chars += len(answer)
        asked[question["kind"]] += 1
        found[question["kind"]] += flat(question["answer"]) in flat(answer)
    kinds = " · ".join(f"{kind} {found[kind]}/{asked[kind]}" for kind in asked)
    print(f"\n{name}: {found.total()}/{asked.total()}\n  {kinds}")
    print(f"  {sorted(took)[len(took) // 2]:.0f} ms/search · {chars // len(took)} characters")


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only-index", action="store_true")
    parser.add_argument("--words", action="store_true")
    asked = parser.parse_args()
    load_settings(environment=True, resolve_mcp_env=False)
    options = tool_search_options({})
    factory = None if asked.words else embeddings.factory(options, paths.PROJECT_DIR)
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        vault = write_corpus(folder)
        index = open_index(factory, options["embeddings_id"])
        notes = Notes(
            vault / "Proyectos",
            factory,
            options["embeddings_id"],
            {"enabled": True, "vault": str(vault)},
        )
        start = time.perf_counter()
        for place in (index, notes.index):
            await (await place.prepare())
        print(f"Eurus: indexed in {time.perf_counter() - start:.1f} s")
        await measure("Eurus", lambda query: memory_search(index, query, notes=notes))
        await measure("Eurus, more pieces", lambda query: with_more(index, notes, query))
        if not asked.only_index:
            await measure_cognee(index, notes)


async def measure_cognee(index: MemoryIndex, notes: Notes) -> None:
    cognee = open_cognee(["memory", "notes"], notes)
    try:
        start = time.perf_counter()
        cognee.refresh()
        await cognee.synced()
        if not cognee.spent:
            sys.exit("cognee did not save anything: see the warnings above")
        dollars = sum(cognee.spent[kind] * price for kind, price in DOLLARS_PER_TOKEN.items())
        print(f"\ncognee: saved in {time.perf_counter() - start:.0f} s, ${dollars:.3f}")
        print(f"  tokens: {dict(cognee.spent)}")
        await measure(
            "cognee", lambda query: memory_search(index, query, notes=notes, cognee=cognee)
        )
    finally:
        await cognee.close()
    peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    print(f"  {peak / (1e6 if sys.platform == 'darwin' else 1e3):.0f} MB of memory")


asyncio.run(main())
