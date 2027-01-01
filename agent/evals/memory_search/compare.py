"""`memory_search` con el índice de Eurus y con cognee, sobre los mismos textos y preguntas.

    uv run python evals/memory_search/compare.py            # textos inventados (corpus.json)
    uv run python evals/memory_search/compare.py --real     # una copia de tu memoria y tus notas

Cuenta una pregunta cuando el texto que recibe el modelo trae la respuesta. Ver docs/cognee.md."""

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
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import own_memory
from loguru import logger

from eurus.adapters import embeddings
from eurus.adapters.cognee_memory import CogneeMemory
from eurus.adapters.memory_index import MemoryIndex
from eurus.application import context_files
from eurus.config import paths
from eurus.config.settings import load_settings, tool_search_options
from eurus.tools import memory_tool
from eurus.tools.memory_search_tool import memory_search, open_cognee, open_index
from eurus.tools.notes import Notes

CORPUS = Path(__file__).with_name("corpus.json")
SAID_BY = ("user", "assistant")
MORE = {"memory": 8, "sections": 5, "linked": 2}
DATASETS = ("memory", "notes")
FIRST_TEXTS, TEXTS_PER_STEP = 20, 100
TOO_MUCH = 1.5
NAMES = {"today": "Eurus hoy", "more": "Eurus con más recuerdos", "cognee": "cognee"}


def invented(folder: Path) -> tuple[own_memory.Copied, list[dict]]:
    corpus = json.loads(CORPUS.read_text(encoding="utf-8"))
    own_memory.work_in(folder)
    for entry in corpus["archive"]:
        memory_tool._append("archive", entry)
    for number, saved in enumerate(corpus["conversations"]):
        at = datetime.fromisoformat(saved["day"])
        log = context_files.DIR / f"{at:%Y%m%d}-{number:06}.jsonl"
        said = [(role, text) for turn in saved["said"] for role, text in zip(SAID_BY, turn)]
        lines = [json.dumps({"role": r, "text": t, "at": at.timestamp()}) + "\n" for r, t in said]
        log.write_text("".join(lines), encoding="utf-8")
        log.with_suffix(".md").write_text(
            f"# Conversación {log.stem}\n\n## Título\n{saved['title']}\n", encoding="utf-8"
        )
    vault = folder / "notes"
    (vault / ".obsidian").mkdir(parents=True)
    for name, text in corpus["vault"].items():
        note = vault / name
        note.parent.mkdir(parents=True, exist_ok=True)
        note.write_text(text, encoding="utf-8")
    notes = {"enabled": True, "vault": str(vault)}
    return own_memory.Copied(vault / "Proyectos", notes), corpus["questions"]


@dataclass
class Measured:
    found: list[bool] = field(default_factory=list)
    texts: list[str] = field(default_factory=list)
    ms: list[float] = field(default_factory=list)


async def measure(questions: list[dict], search: Callable[[str], Awaitable[str]]) -> Measured:
    out = Measured()
    for question in questions:
        start = time.perf_counter()
        answer = await search(question["question"])
        out.ms.append((time.perf_counter() - start) * 1000)
        out.texts.append(answer)
        out.found.append(own_memory.flat(question["answer"]) in own_memory.flat(answer))
    return out


def report(name: str, questions: list[dict], measured: Measured) -> None:
    asked = Counter(question["kind"] for question in questions)
    found = Counter(q["kind"] for q, hit in zip(questions, measured.found, strict=True) if hit)
    kinds = " · ".join(f"{kind} {found[kind]}/{asked[kind]}" for kind in asked)
    ms, count = sorted(measured.ms), len(questions)
    chars = sum(map(len, measured.texts)) // count
    print(f"\n{NAMES[name]}: {found.total()}/{count}\n  {kinds}")
    print(f"  {ms[count // 2]:.0f} ms por búsqueda, {ms[count * 95 // 100]:.0f} las más lentas")
    print(f"  {chars} caracteres para el modelo")


async def with_more(index: MemoryIndex, notes: Notes, query: str) -> str:
    hits, _ = await index.search(query, k=MORE["memory"])
    in_notes, _ = await notes.found(query, None, None, MORE["sections"], MORE["linked"])
    return "\n\n".join([*(hit.text for hit in hits), in_notes])


class Watched:
    """cognee, counting what it left to the index: that is not its result."""

    def __init__(self, cognee: CogneeMemory) -> None:
        self.cognee, self.missed = cognee, 0

    async def found(self, dataset: str, query: str, k: int) -> str | None:
        known = await self.cognee.found(dataset, query, k)
        self.missed += not known
        return known


async def save(cognee: CogneeMemory, real: bool) -> bool:
    """Everything in cognee; with real texts, after a yes to what it costs and by steps."""
    own_memory.need_key()
    wanted = {name: read() for name, read in cognee.datasets.items()}
    todo = own_memory.pending(cognee, wanted)
    if real and todo:
        own_memory.show_estimate(todo)
        if not own_memory.agreed(f"¿Enviar antes {FIRST_TEXTS} para medir el costo real?"):
            return False
    todo.sort(key=lambda doc: doc["day"], reverse=True)
    total, limit, allowed = sum(map(own_memory.calls, todo)), FIRST_TEXTS, float("inf")
    print("\nPreparando cognee; la primera vez instala 1,4 GB.", flush=True)
    try:
        await cognee.ready()
    except RuntimeError:
        print(f"cognee no arrancó. El motivo está en {cognee.folder / 'worker.log'}")
        return False
    seconds = 0.0
    while True:
        later = {id(doc) for doc in todo[limit if real else len(todo) :]}
        now = {
            name: {key: doc for key, doc in docs.items() if id(doc) not in later}
            for name, docs in wanted.items()
        }
        cognee.datasets = {name: lambda docs=docs: docs for name, docs in now.items()}
        start = time.perf_counter()
        cognee.refresh()
        await cognee.synced()
        seconds += time.perf_counter() - start
        spent = own_memory.dollars(cognee.spent)
        if own_memory.pending(cognee, now):
            print("cognee se detuvo; el motivo está en compare.log o en cognee/worker.log.")
            print("Si lo repites, lo ya guardado no se paga otra vez.")
            return False
        if not later:
            break
        done = sum(map(own_memory.calls, todo[:limit]))
        rest = (total - done) / done
        print(f"  faltan {len(later)} textos · {spent:.3f} USD · {seconds:.0f} s", flush=True)
        if limit == FIRST_TEXTS:
            print(
                f"  El resto: unos {spent * rest:.2f} USD y {own_memory.minutes(seconds * rest)}."
            )
        if limit == FIRST_TEXTS or spent > allowed:
            if not own_memory.agreed(f"Van {spent:.2f} USD. ¿Enviar el resto?"):
                return False
            allowed = spent * (1 + rest) * TOO_MUCH
        limit += TEXTS_PER_STEP
    print(f"\ncognee guardó {len(todo)} textos en {seconds:.0f} s, {spent:.3f} USD")
    print(f"  tokens: {cognee.spent['input']} de entrada, {cognee.spent['output']} de salida")
    return True


def side_by_side(measured: dict[str, Measured]) -> None:
    combined = Counter(zip(*(m.found for m in measured.values()), strict=True))
    print("\nPreguntas que acierta cada combinación:")
    for hits, count in combined.most_common():
        who = [NAMES[name] for name, hit in zip(measured, hits, strict=True) if hit]
        print(f"  {count}: {' + '.join(who) or 'ninguno'}")


async def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--real", action="store_true", help="una copia de tu memoria y tus notas")
    parser.add_argument("--only", choices=DATASETS, help="solo la memoria o solo las notas")
    parser.add_argument("--days", type=int, help="solo lo de los últimos días")
    parser.add_argument("--questions", type=int, default=30, help="preguntas que escribe Claude")
    parser.add_argument("--only-index", action="store_true", help="sin cognee")
    parser.add_argument("--words", action="store_true", help="sin el modelo de significado")
    asked = parser.parse_args()
    settings = load_settings(environment=True, resolve_mcp_env=False)
    logger.remove()
    if asked.real:
        folder = own_memory.FOLDER
        folder.mkdir(parents=True, exist_ok=True)
        logger.add(folder / "compare.log", level="INFO")
        await run(asked, folder, *await own_memory.real(settings, asked))
        print(f"\nEl detalle quedó en {folder}. Tiene textos tuyos: bórrala cuando termines.")
    else:
        logger.add(sys.stderr, level="WARNING")
        with tempfile.TemporaryDirectory() as temporary:
            await run(asked, Path(temporary), *invented(Path(temporary)))


async def run(
    asked: argparse.Namespace, folder: Path, copied: own_memory.Copied, questions: list[dict]
) -> None:
    options = tool_search_options({})
    factory = None if asked.words else embeddings.factory(options, paths.PROJECT_DIR)
    index = open_index(factory, options["embeddings_id"])
    notes = Notes(copied.projects, factory, options["embeddings_id"], copied.notes)
    start = time.perf_counter()
    for place in (index, notes.index):
        await (await place.prepare())
    print(f"\nEurus preparó su índice en {time.perf_counter() - start:.1f} s, sin enviar nada")
    measured = {
        "today": await measure(questions, lambda q: memory_search(index, q, notes=notes)),
        "more": await measure(questions, lambda q: with_more(index, notes, q)),
    }
    for name, result in measured.items():
        report(name, questions, result)
    if not asked.only_index:
        cognee = open_cognee([asked.only] if asked.only else list(DATASETS), notes)
        watched = Watched(cognee)
        try:
            if await save(cognee, asked.real):
                measured["cognee"] = await measure(
                    questions, lambda q: memory_search(index, q, notes=notes, cognee=watched)
                )
        finally:
            await cognee.close()
        if "cognee" in measured:
            report("cognee", questions, measured["cognee"])
            unit = 1e6 if sys.platform == "darwin" else 1e3
            peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / unit
            print(f"  {peak:.0f} MB de memoria · {watched.missed} búsquedas las contestó Eurus")
    side_by_side(measured)
    if asked.real:
        own_memory.write_details(questions, {name: m.texts for name, m in measured.items()})


if __name__ == "__main__":
    asyncio.run(main())
