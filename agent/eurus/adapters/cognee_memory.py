"""cognee as the search of `memory_search` (docs/cognee.md). The Markdown files stay the source:
its graph is derived from them, like the index of memory_index.py, and answers in its place."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections import Counter
from collections.abc import Callable, Mapping
from datetime import datetime
from itertools import count
from pathlib import Path

from eurus.adapters.memory_index import Sources
from eurus.adapters.observability.logging import logger
from eurus.config.settings import child_env
from eurus.tools.markdown_docs import write_document

WORKER = Path(__file__).with_name("cognee_worker.py")
MODEL = "claude-haiku-5-5"
SEARCH_SECONDS = 2.0
CLOSE_SECONDS = 2.0
LINE_LIMIT = 2**26
BATCH = 20
HEADINGS = {
    "Fact conflicts": "What changed, with the value that holds now:",
    "Relevant passages": "Best matches first:",
    "Relevant entities": "Related facts:",
}
RESTATED = re.compile(r"^- (Document chunk mentions |.* is an? [\w ]+\.$)")


def documents(sources: Sources, split: str = "") -> dict[str, dict]:
    """What cognee stores, by name: one document per source, and one per entry of `split`, so
    that changing an entry costs one call to the model."""
    out = {}
    for name, (_, read) in sources.items():
        said = [(at, text) for at, text in read() if text.strip()]
        groups = [[entry] for entry in said] if name == split else [said] if said else []
        for group in groups:
            at, text = group[0][0], "\n".join(text for _, text in group)
            digest = hashlib.sha256(text.encode()).hexdigest()
            key = f"{name}/{digest[:16]}" if name == split else name
            day = f"{datetime.fromtimestamp(at):%Y-%m-%d}" if at else ""
            heading = f"[{' · '.join(filter(None, (day, name)))}]"
            out[key] = {"name": key, "text": f"{heading} {text}", "day": day, "digest": digest}
    return out


def compact(context: str) -> str:
    """cognee's context without the instructions around it or the lines that restate a passage."""
    parts = re.split(r"^`?## (.+)$", context.rstrip("`\n"), flags=re.M)
    sections = dict(zip(parts[1::2], parts[2::2], strict=True))
    out = []
    for title, heading in HEADINGS.items():
        lines = sections.get(title, "").strip().splitlines()
        if title == "Relevant entities":
            lines = [li for li in lines if li.startswith("- ") and not RESTATED.match(li)]
        if text := "\n".join(dict.fromkeys(lines)).strip():
            out.append(f"{heading}\n{text}")
    return "\n\n".join(out)


class CogneeMemory:
    def __init__(
        self,
        folder: Path,
        datasets: Mapping[str, Callable[[], dict[str, dict]]],
        key: str,
        command: tuple[str, ...] = ("uv", "run", "--script", str(WORKER)),
    ) -> None:
        self.folder, self.datasets = folder, datasets
        self._key, self._command = key, command
        self._process: asyncio.subprocess.Process | None = None
        self._reading: asyncio.Task | None = None
        self._syncing: asyncio.Task | None = None
        self._again = False
        self._replies: dict[int, asyncio.Future] = {}
        self._ids = count(1)
        self.spent: Counter[str] = Counter()

    def refresh(self) -> None:
        """Brings the graph up to date with the files, without waiting for it."""
        if not self._key:
            logger.warning("cognee | no Anthropic key: searching as without it")
        elif self._syncing is None or self._syncing.done():
            self._syncing = asyncio.create_task(self._sync_all())
        else:
            self._again = True

    async def synced(self) -> None:
        if self._syncing is not None:
            await self._syncing

    async def found(self, dataset: str, query: str, k: int) -> str | None:
        """None: cognee has nothing to answer with yet, or takes too long."""
        if dataset not in self.datasets or not self.saved(dataset) or not self._running():
            return None
        try:
            reply = await asyncio.wait_for(
                self._ask("search", dataset=dataset, query=query, k=k), SEARCH_SECONDS
            )
        except (TimeoutError, RuntimeError) as exc:
            logger.warning("cognee | not searched: {}", exc or "too slow")
            return None
        return compact(reply["context"])

    async def ready(self) -> None:
        """Waits for the worker, which the first time installs cognee."""
        await self._start()
        await self._ask("ready")

    async def close(self) -> None:
        for task in (self._syncing, self._reading):
            if task is not None:
                task.cancel()
        if self._running():
            self._process.stdin.close()
            try:
                await asyncio.wait_for(self._process.wait(), CLOSE_SECONDS)
            except TimeoutError:
                self._process.kill()
                await self._process.wait()

    def _running(self) -> bool:
        return self._process is not None and self._process.returncode is None

    def _ledger_path(self, dataset: str) -> Path:
        return self.folder / f"{dataset}.json"

    def saved(self, dataset: str) -> dict[str, str]:
        """The documents already in the graph, with what they said."""
        path = self._ledger_path(dataset)
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    async def _sync_all(self) -> None:
        self._again = True
        try:
            while self._again:
                self._again = False
                for dataset in self.datasets:
                    await self._sync(dataset)
        except (RuntimeError, OSError) as exc:
            logger.warning("cognee | not up to date: {}", exc)

    async def _sync(self, dataset: str) -> None:
        wanted = await asyncio.to_thread(self.datasets[dataset])
        kept = self.saved(dataset)
        gone = [name for name in kept if name not in wanted]
        changed = [doc for name, doc in wanted.items() if kept.get(name) != doc["digest"]]
        await self._start()
        for start in range(0, max(len(changed), bool(gone)), BATCH):
            batch = changed[start : start + BATCH]
            replaced = [doc["name"] for doc in batch if doc["name"] in kept]
            reply = await self._ask("sync", dataset=dataset, changed=batch, gone=gone + replaced)
            self.spent.update(reply["spent"])
            for name in gone:
                kept.pop(name)
            gone = []
            kept |= {doc["name"]: doc["digest"] for doc in batch}
            write_document(self._ledger_path(dataset), json.dumps(kept, ensure_ascii=False))
            logger.info("cognee | {}: {} documents, spent {}", dataset, len(kept), dict(self.spent))

    async def _start(self) -> None:
        if self._running():
            return
        self.folder.mkdir(parents=True, exist_ok=True)
        with (self.folder / "worker.log").open("wb") as log:
            self._process = await asyncio.create_subprocess_exec(
                *self._command,
                cwd=self.folder,
                env=self._worker_environment(),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=log,
                limit=LINE_LIMIT,
            )
        self._reading = asyncio.create_task(self._read_replies(self._process))

    def _worker_environment(self) -> dict[str, str]:
        kept = {k: v for k, v in child_env().items() if not k.startswith("AWS_")}
        return {
            "LLM_PROVIDER": "anthropic",
            "LLM_MODEL": f"anthropic/{MODEL}",
            "LLM_API_KEY": self._key,
            "EMBEDDING_PROVIDER": "fastembed",
            "EMBEDDING_MODEL": "Xenova/multilingual-e5-small",
            "EMBEDDING_DIMENSIONS": "384",
            **kept,
            "TELEMETRY_DISABLED": "true",
            "CACHING": "false",
            "LOG_LEVEL": "ERROR",
            "COGNEE_LOGS_DIR": str(self.folder / "logs"),
            "SYSTEM_ROOT_DIRECTORY": str(self.folder / "system"),
            "DATA_ROOT_DIRECTORY": str(self.folder / "data"),
        }

    async def _ask(self, op: str, **args) -> dict:
        number = next(self._ids)
        reply = self._replies[number] = asyncio.get_running_loop().create_future()
        try:
            request = json.dumps({"id": number, "op": op, "args": args})
            self._process.stdin.write(request.encode() + b"\n")
            await self._process.stdin.drain()
            answer = await reply
        except ConnectionError as exc:
            raise RuntimeError(f"the worker is gone: {exc}") from exc
        finally:
            self._replies.pop(number, None)
        if "error" in answer:
            raise RuntimeError(answer["error"])
        return answer

    async def _read_replies(self, process: asyncio.subprocess.Process) -> None:
        async for line in process.stdout:
            answer = json.loads(line)
            if (reply := self._replies.get(answer["id"])) and not reply.done():
                reply.set_result(answer)
        for reply in self._replies.values():
            if not reply.done():
                reply.set_exception(RuntimeError("the worker ended"))
