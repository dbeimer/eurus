import json
from types import SimpleNamespace

import pytest

from eurus.adapters.livekit import conversation_history
from eurus.application import context_files as cf
from eurus.application.state import ConversationState
from eurus.config import paths
from eurus.tools.memory_search_tool import memory_search, open_index


def rpc(monkeypatch, tmp_path):
    monkeypatch.setattr(cf, "DIR", tmp_path / "conversations")
    monkeypatch.setattr(cf, "KEEP", 30)
    methods = {}
    participant = SimpleNamespace(register_rpc_method=lambda name, fn: methods.setdefault(name, fn))
    index = open_index()
    runtime = SimpleNamespace(
        agent=SimpleNamespace(memory_index=index, refresh_memory=index.refresh)
    )
    conversation_history.register(participant, runtime)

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
    assert "20260101-100000" in await memory_search(open_index(), "vieja")
    assert (await call("conversationDelete", id="20260102-100000"))["code"] == "current"
    assert (await call("conversationDelete", id="20260101-100000"))["code"] == "deleted"
    assert not list(cf.DIR.glob("20260101-100000.*"))
    assert b"viej" not in paths.MEMORY_INDEX_PATH.read_bytes()  # neither the text nor its stem
    listed = (await call("conversationList"))["conversations"]
    assert [c["id"] for c in listed] == ["20260102-100000"]
    assert (await call("conversationDelete", id="../last"))["code"] == "not_found"


@pytest.mark.asyncio
async def test_long_conversation_resumes_compacted_and_a_short_one_whole(monkeypatch, tmp_path):
    import asyncio
    from unittest.mock import AsyncMock, Mock

    from livekit.agents import llm

    from eurus.adapters.livekit import conversation_context as cc
    from eurus.adapters.livekit.session import SessionRuntime

    monkeypatch.setattr(cf, "DIR", tmp_path / "conversations")
    monkeypatch.setattr(cf, "KEEP", 30)
    monkeypatch.setattr(cc, "summarize", AsyncMock(return_value="resumen breve"))
    for cid, count in (("20260101-100000", cc.LONG + 2), ("20260102-100000", cc.LONG)):
        cf.start(cid)
        for i in range(count):
            cf.message("assistant" if i % 2 else "user", f"mensaje {i}")
    cf.start("20260103-100000")
    cf.message("user", "hoy")

    runtime = SessionRuntime(Mock(_activity=None))
    runtime.state.state = "listening"

    async def update(ctx):
        runtime.agent.chat_ctx = ctx

    async def done():
        runtime.state.result = SimpleNamespace(code="reset_complete")
        runtime.agent.chat_ctx = llm.ChatContext()

    def launch(_what):
        runtime.interaction.task = asyncio.ensure_future(done())
        return True

    runtime.agent = SimpleNamespace(chat_ctx=llm.ChatContext(), update_chat_ctx=update)
    runtime.interaction = SimpleNamespace(launch=launch, task=None)
    methods = {}
    participant = SimpleNamespace(register_rpc_method=lambda name, fn: methods.setdefault(name, fn))
    conversation_history.register(participant, runtime)

    async def resume(cid):
        data = SimpleNamespace(payload=json.dumps({"id": cid}))
        assert json.loads(await methods["conversationResume"](data))["code"] == "resumed"
        await asyncio.gather(*runtime._event_tasks)
        return [i.text_content for i in runtime.agent.chat_ctx.items]

    assert await resume("20260101-100000") == [cc.COMPACTED + "resumen breve"]
    kept = cf.messages("20260101-100000")  # the window reads it whole
    assert len(kept) == cc.LONG + 3 and kept[-1]["role"] == "summary"
    assert not cc.is_long("20260101-100000")  # already compacted: not again
    assert len(await resume("20260102-100000")) == cc.LONG


@pytest.mark.asyncio
async def test_the_voice_offer_resumes_compacted_once_its_reply_ends(monkeypatch, tmp_path):
    from unittest.mock import AsyncMock, Mock

    from livekit.agents import llm

    from eurus.adapters.livekit import conversation_context as cc

    monkeypatch.setattr(cf, "DIR", tmp_path / "conversations")
    monkeypatch.setattr(cf, "KEEP", 30)
    cf.start("20260101-100000")
    for i in range(cc.LONG + 2):
        cf.message("assistant" if i % 2 else "user", f"mensaje {i}")
    cf.start()
    agent = SimpleNamespace(
        chat_ctx=llm.ChatContext(), update_chat_ctx=AsyncMock(), rebuild=AsyncMock()
    )
    runtime = Mock(
        state=ConversationState(),
        session=Mock(_activity=None),
        agent=agent,
        bus=SimpleNamespace(emit=AsyncMock()),
    )
    agent.resume_offer = offer = cc.ResumeOffer(runtime, "20260101-100000", 0, [], True)
    assert (await offer._resume(None)).startswith("resumed")
    runtime.request_compact.assert_called_once_with("resume")
    runtime.session.llm.forget.assert_called_once_with()
