# /// script
# requires-python = ">=3.12,<3.14"
# dependencies = ["cognee[anthropic]==1.6.21"]
# ///
"""cognee in its own process and environment: its pins lower four of Eurus' packages
(docs/cognee.md). One JSON request per line on stdin, one JSON reply per line on stdout."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from uuid import NAMESPACE_URL, uuid5

CHUNK_TOKENS = 256
EMBEDDINGS = "Xenova/multilingual-e5-small"  # the one of `tool_search.embeddings`

replies = os.fdopen(os.dup(1), "w", encoding="utf-8")
os.dup2(2, 1)  # cognee prints to stdout

import cognee  # noqa: E402
from cognee import SearchType  # noqa: E402
from cognee.modules.operations.usage_accumulator import operation_usage_scope  # noqa: E402
from cognee.tasks.ingestion.data_item import DataItem  # noqa: E402


def add_eurus_embeddings() -> None:
    from fastembed import TextEmbedding
    from fastembed.common.model_description import ModelSource, PoolingType

    TextEmbedding.add_custom_model(
        model=EMBEDDINGS,
        sources=ModelSource(hf=EMBEDDINGS),
        model_file="onnx/model_quantized.onnx",
        pooling=PoolingType.MEAN,
        normalization=True,
        dim=384,
    )


async def dataset_id(name: str):
    return next((d.id for d in await cognee.datasets.list_datasets() if d.name == name), None)


async def sync(dataset: str, changed: list[dict], gone: list[str]) -> None:
    def data_id(name: str):
        return uuid5(NAMESPACE_URL, f"{dataset}/{name}")

    if gone:
        known = await dataset_id(dataset)
        for name in gone if known else []:
            await cognee.forget(data_id=data_id(name), dataset_id=known)
    if changed:
        items = [
            DataItem(
                data=item["text"],
                data_id=data_id(item["name"]),
                external_metadata={"effective_date": item["day"]} if item["day"] else None,
                literal_text=True,
            )
            for item in changed
        ]
        await cognee.add(items, dataset_name=dataset)
        await cognee.cognify([dataset], chunk_size=CHUNK_TOKENS)
        await cognee.improve(dataset, review_conflicts=True)


async def sync_counting(**changes) -> dict:
    with operation_usage_scope() as usage:
        await sync(**changes)
    return {"spent": {"input": usage.tokens_in, "output": usage.tokens_out}}


async def ready() -> dict:
    return {}


async def search(dataset: str, query: str, k: int) -> dict:
    found = await cognee.recall(
        query,
        query_type=SearchType.HYBRID_COMPLETION,
        only_context=True,
        datasets=[dataset],
        top_k=k,
    )
    return {"context": "\n".join(entry.text for entry in found or [])}


async def answer(request: dict) -> None:
    try:
        reply = await {"ready": ready, "sync": sync_counting, "search": search}[request["op"]](
            **request["args"]
        )
    except Exception as exc:
        reply = {"error": f"{type(exc).__name__}: {exc}"}
    replies.write(json.dumps({"id": request["id"], **reply}) + "\n")
    replies.flush()


async def main() -> None:
    if os.environ.get("EMBEDDING_MODEL") == EMBEDDINGS:
        add_eurus_embeddings()
    requests = asyncio.StreamReader(limit=2**26)
    await asyncio.get_running_loop().connect_read_pipe(
        lambda: asyncio.StreamReaderProtocol(requests), sys.stdin
    )
    running = set()
    while line := await requests.readline():
        task = asyncio.create_task(answer(json.loads(line)))
        running.add(task)
        task.add_done_callback(running.discard)
    os._exit(0)  # waiting for cognee's threads takes seconds


if __name__ == "__main__":
    asyncio.run(main())
