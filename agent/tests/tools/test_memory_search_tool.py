import json
from datetime import datetime, timedelta

import pytest

from eurus.application import context_files as cf
from eurus.tools import memory_search_tool as ms
from eurus.tools import memory_tool


@pytest.fixture
def index(tmp_path, monkeypatch):
    monkeypatch.setattr(memory_tool, "MEMORY_DIR", tmp_path / "memory")
    monkeypatch.setattr(cf, "KEEP", 30)
    monkeypatch.setattr(cf, "_early", [])
    return ms.open_index()


def conversation(days_ago: int, *said: tuple[str, str]) -> str:
    then = datetime.now() - timedelta(days=days_ago)
    cid = cf.start(f"{then:%Y%m%d-%H%M%S}")
    for role, text in said:
        if role == "user":
            cf.set_title(text)
        cf.message(role, text)
    log = cf.DIR / f"{cid}.jsonl"
    lines = [json.loads(line) | {"at": then.timestamp()} for line in log.read_text().splitlines()]
    log.write_text("".join(json.dumps(m) + "\n" for m in lines))
    cf.start()
    return cid


@pytest.mark.asyncio
async def test_what_was_decided_last_week(index):
    old = conversation(40, ("user", "¿Usamos Postgres?"), ("assistant", "Quedamos en Postgres."))
    week = conversation(
        6, ("user", "¿Y la base de datos?"), ("assistant", "Decidimos pasar a SQLite.")
    )
    out = await ms.memory_search(index, since="13", until="1")
    assert week in out and "«¿Y la base de datos?»" in out and old not in out
    out = await ms.memory_search(index, "decidimos", since="13")
    assert "Usuario: ¿Y la base de datos?\nEurus: Decidimos pasar a SQLite." in out
    assert "Postgres" not in out
    out = await ms.memory_search(index, conversation=week)
    assert out == "Usuario: ¿Y la base de datos?\nEurus: Decidimos pasar a SQLite."


@pytest.mark.asyncio
async def test_archive_and_conversations_answer_together(index):
    await memory_tool.memory(None, "add", "archive", "2026-03-01: El contrato vence en junio")
    conversation(3, ("user", "Renueva el contrato"), ("assistant", "Listo."))
    out = await ms.memory_search(index, "contrato")
    assert "[2026-03-01 · archive] El contrato vence en junio" in out
    assert "Usuario: Renueva el contrato" in out
    assert "Nothing found" in await ms.memory_search(index, "jirafa")


@pytest.mark.asyncio
async def test_beyond_the_kept_ones_a_conversation_is_still_found(index, monkeypatch):
    cid = conversation(90, ("user", "La clave del portón es verde"), ("assistant", "Anotado."))
    monkeypatch.setattr(cf, "KEEP", 1)
    conversation(1, ("user", "Hola"), ("assistant", "Hola."))
    assert [c["title"] for c in cf.listing()] == ["Hola"]
    assert "portón" in await ms.memory_search(index, "portón")
    cf.forget(cid)
    assert "Nothing found" in await ms.memory_search(index, "portón")


@pytest.mark.asyncio
async def test_of_the_live_conversation_only_what_was_compacted(index):
    cf.start()
    cf.message("user", "El hotel es el Mirador")
    assert "Nothing found" in await ms.memory_search(index, "Mirador")
    cf.message("summary", "Se habló de un hotel")
    cf.message("user", "¿Cómo se llamaba el hotel?")
    out = await ms.memory_search(index, "hotel")
    assert "El hotel es el Mirador" in out and "llamaba" not in out


@pytest.mark.asyncio
async def test_a_conversation_without_messages_gives_its_summary(index):
    cf.start("20260101-100000")
    cf.set_title("el informe")
    cf.set_summary("Quedó pendiente enviar el informe a Rosa.")
    cf.start()
    assert "enviar el informe a Rosa" in await ms.memory_search(index, "Rosa")


@pytest.mark.asyncio
async def test_a_wrong_date_or_id_is_said(index):
    assert "take a date" in await ms.memory_search(index, "x", since="ayer")
    assert "No saved conversation" in await ms.memory_search(index, conversation="../last")


@pytest.mark.asyncio
async def test_a_name_nobody_said_is_told(index):
    conversation(3, ("user", "Renueva los contratos"), ("assistant", "Listo."))
    out = await ms.memory_search(index, "el contrato de Forjandi")
    assert "Renueva los contratos" in out and "of the period: Forjandi." in out
    assert "of the period" not in await ms.memory_search(index, "el contrato")


class Graph:
    """Stands for CogneeMemory: what it knows of each dataset."""

    def __init__(self, **known: str) -> None:
        self.known = known

    async def found(self, dataset: str, query: str, k: int) -> str | None:
        return self.known.get(dataset)


@pytest.mark.asyncio
async def test_cognee_answers_in_place_of_the_index(index):
    conversation(3, ("user", "Renueva el contrato"), ("assistant", "Listo."))
    graph = Graph(memory="El contrato vence en junio")
    out = await ms.memory_search(index, "contrato de Forjandi", cognee=graph)
    assert "El contrato vence en junio" in out and "Renueva" not in out
    assert "of the period: Forjandi." in out


@pytest.mark.asyncio
async def test_the_index_answers_what_cognee_cannot(index):
    conversation(3, ("user", "Renueva el contrato"), ("assistant", "Listo."))
    assert "Renueva" in await ms.memory_search(index, "contrato", cognee=Graph())
    dated = await ms.memory_search(index, "contrato", since="7", cognee=Graph(memory="otro"))
    assert "Renueva" in dated and "otro" not in dated
