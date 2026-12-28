import json
from types import SimpleNamespace

import pytest

from eurus.adapters.livekit import conversation_history
from eurus.application import context_files as cf


def rpc(monkeypatch, tmp_path):
    monkeypatch.setattr(cf, "DIR", tmp_path / "conversations")
    monkeypatch.setattr(cf, "KEEP", 30)
    methods = {}
    participant = SimpleNamespace(register_rpc_method=lambda name, fn: methods.setdefault(name, fn))
    conversation_history.register(participant, runtime=None)

    async def call(name, **payload):
        return json.loads(await methods[name](SimpleNamespace(payload=json.dumps(payload))))

    return call


async def whole(call, cid) -> dict:
    """`conversationRead` as a client does it: part by part."""
    doc, offset = "", 0
    while offset is not None:
        reply = await call("conversationRead", id=cid, offset=offset)
        assert len(json.dumps(reply).encode()) < 15 * 1024  # LiveKit's RPC limit
        doc, offset = doc + reply["part"], reply["next"]
    return json.loads(doc)


@pytest.mark.asyncio
async def test_a_long_conversation_is_read_whole(monkeypatch, tmp_path):
    call = rpc(monkeypatch, tmp_path)
    cf.start("20260101-100000")
    texts = [f'{i} «ñandú» "cita"\n' + "é\\" * 900 for i in range(12)]
    for text in texts:
        cf.message("user", text)
    read = await whole(call, "20260101-100000")
    assert [m["text"] for m in read["messages"]] == texts


@pytest.mark.asyncio
async def test_list_read_and_unknown_id(monkeypatch, tmp_path):
    call = rpc(monkeypatch, tmp_path)
    cf.start("20260101-100000")
    cf.note("ventana abierta: «Informe»")
    cf.set_summary("Se revisó el informe.")
    listed = (await call("conversationList"))["conversations"]
    assert [(c["id"], c["current"], c["events"]) for c in listed] == [("20260101-100000", True, 1)]
    read = await whole(call, "20260101-100000")
    assert read["summary"] == "Se revisó el informe." and len(read["events"]) == 1
    assert read["events"][0].endswith("ventana abierta: «Informe»")
    assert (await call("conversationRead", id="../last"))["code"] == "not_found"
    # The current one is never "resumed": nothing is reset.
    assert (await call("conversationResume", id="20260101-100000"))["code"] == "unchanged"
    assert (await call("conversationResume", id="nope"))["code"] == "not_found"


@pytest.mark.asyncio
async def test_parts_come_from_one_document_while_the_conversation_grows(monkeypatch, tmp_path):
    call = rpc(monkeypatch, tmp_path)
    cf.start("20260101-100000")
    for i in range(6):
        cf.message("user", f"{i} " + "x" * 3000)
    first = await call("conversationRead", id="20260101-100000", offset=0)
    cf.message("assistant", "llega mientras se lee")  # shifts a rebuilt document
    doc, offset = first["part"], first["next"]
    while offset is not None:
        reply = await call("conversationRead", id="20260101-100000", offset=offset)
        doc, offset = doc + reply["part"], reply["next"]
    assert len(json.loads(doc)["messages"]) == 6


@pytest.mark.asyncio
async def test_delete_a_saved_conversation_but_never_the_current(monkeypatch, tmp_path):
    call = rpc(monkeypatch, tmp_path)
    cf.start("20260101-100000")
    cf.message("user", "vieja")
    cf.start("20260102-100000")
    cf.message("user", "actual")
    assert (await call("conversationDelete", id="20260102-100000"))["code"] == "current"
    assert (await call("conversationDelete", id="20260101-100000"))["code"] == "deleted"
    assert not list(cf.DIR.glob("20260101-100000.*"))
    listed = (await call("conversationList"))["conversations"]
    assert [c["id"] for c in listed] == ["20260102-100000"]
    assert (await call("conversationDelete", id="../last"))["code"] == "not_found"
