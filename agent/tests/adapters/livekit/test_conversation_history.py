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


@pytest.mark.asyncio
async def test_list_read_and_unknown_id(monkeypatch, tmp_path):
    call = rpc(monkeypatch, tmp_path)
    cf.start("20260101-100000")
    cf.note("ventana abierta: «Informe»")
    cf.set_summary("Se revisó el informe.")
    listed = (await call("conversationList"))["conversations"]
    assert [(c["id"], c["current"], c["events"]) for c in listed] == [("20260101-100000", True, 1)]
    read = await call("conversationRead", id="20260101-100000")
    assert read["summary"] == "Se revisó el informe." and len(read["events"]) == 1
    assert read["events"][0].endswith("ventana abierta: «Informe»")
    assert (await call("conversationRead", id="../last"))["code"] == "not_found"
    # The current one is never "resumed": nothing is reset.
    assert (await call("conversationResume", id="20260101-100000"))["code"] == "unchanged"
    assert (await call("conversationResume", id="nope"))["code"] == "not_found"
