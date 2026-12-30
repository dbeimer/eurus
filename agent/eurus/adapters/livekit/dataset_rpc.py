"""Ajustes → «Registro para entrenar»: what the record takes and deleting it (docs/dataset.md)."""

from __future__ import annotations

import asyncio
import json

from loguru import logger

from eurus.agent import dataset


def register(participant) -> None:
    """RPC `datasetInfo`, `datasetClear`."""

    async def dataset_info(data) -> str:
        return json.dumps({"ok": True, **await asyncio.to_thread(dataset.info)})

    async def dataset_clear(data) -> str:
        """Deletes the record's own files; never `synthetic/` or the seed logs."""
        days = await asyncio.to_thread(dataset.clear)
        logger.info("Dataset cleared from the client | days={}", days)
        return json.dumps({"ok": True, **await asyncio.to_thread(dataset.info)})

    participant.register_rpc_method("datasetInfo", dataset_info)
    participant.register_rpc_method("datasetClear", dataset_clear)
