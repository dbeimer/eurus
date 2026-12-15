import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from eurus.adapters.livekit.client_tools import build_tools, fetch_manifest

MANIFEST = {
    "platform": "desktop",
    "version": "1",
    "client_id": "u",
    "tools": [
        {
            "namespace": "content",
            "name": "show",
            "description": "Open a window",
            "rpc_method": "showContent",
            "input_schema": {"type": "object", "properties": {"title": {"type": "string"}}},
        },
        {
            "namespace": "x",
            "name": "bad",
            "description": "",
            "rpc_method": "m",
            "input_schema": {"type": 42},
        },
        {
            "namespace": "content",
            "name": "show",
            "description": "dup",
            "rpc_method": "m",
            "input_schema": {"type": "object"},
        },
    ],
}


def room(reply):
    return SimpleNamespace(
        local_participant=SimpleNamespace(perform_rpc=AsyncMock(return_value=reply))
    )


@pytest.mark.asyncio
async def test_valid_entries_become_tools_that_call_the_client_back():
    r = room('{"success": true}')
    tools = build_tools(r, "u", MANIFEST, reserved={"get_time"})
    assert [t.info.name for t in tools] == ["client_content_show"]
    assert tools[0].info.raw_schema["parameters"] == MANIFEST["tools"][0]["input_schema"]
    result = await tools[0]({"title": "Hola"})
    assert result == '{"success": true}'
    call = r.local_participant.perform_rpc.call_args.kwargs
    assert call["destination_identity"] == "u" and call["method"] == "showContent"
    assert json.loads(call["payload"]) == {"title": "Hola"}


@pytest.mark.asyncio
async def test_manifest_without_tools_is_rejected():
    with pytest.raises(ValueError, match="missing tools"):
        await fetch_manifest(room('{"platform": "desktop"}'), "u")
    assert (await fetch_manifest(room(json.dumps(MANIFEST)), "u"))["platform"] == "desktop"


@pytest.mark.asyncio
async def test_handshake_retries_only_an_unacked_request():
    from livekit import rtc

    lost = rtc.RpcError(rtc.RpcError.ErrorCode.CONNECTION_TIMEOUT, "Connection timeout")
    r = room(None)
    r.local_participant.perform_rpc.side_effect = [lost, json.dumps(MANIFEST)]
    assert (await fetch_manifest(r, "u"))["platform"] == "desktop"

    missing = rtc.RpcError(rtc.RpcError.ErrorCode.UNSUPPORTED_METHOD, "Method not supported")
    r.local_participant.perform_rpc.side_effect = [missing, json.dumps(MANIFEST)]
    with pytest.raises(rtc.RpcError):
        await fetch_manifest(r, "u")


@pytest.mark.asyncio
async def test_gzipped_manifest_is_accepted():
    import base64
    import gzip

    packed = base64.b64encode(gzip.compress(json.dumps(MANIFEST).encode())).decode()
    assert (await fetch_manifest(room(packed), "u"))["tools"] == MANIFEST["tools"]


@pytest.mark.asyncio
async def test_long_client_replies_are_redeemed_chunk_by_chunk():
    from eurus.adapters.livekit.client_tools import call_long

    parts = ['{"ok": true, "text": "', "ñ" * 10, '"}']

    async def perform_rpc(*, method, payload, **_):
        if method == "viewSpecs":
            return json.dumps({"ok": True, "chunks": "t1", "count": len(parts)})
        assert method == "rpcChunk"
        return parts[json.loads(payload)["index"]]

    r = SimpleNamespace(local_participant=SimpleNamespace(perform_rpc=perform_rpc))
    assert json.loads(await call_long(r, "u", "viewSpecs", {})) == {"ok": True, "text": "ñ" * 10}
    assert await call_long(room("plain text"), "u", "x", {}) == "plain text"


def _shared_manifest(shared):
    entry = {
        "namespace": "content",
        "name": "show",
        "description": "Open a window",
        "rpc_method": "showContent",
        "input_schema": {"type": "object"},
    }
    if shared is not None:
        entry["shared"] = shared
    return {"client": {"id": "eurus-desktop", "form": "desktop", "os": "macos"}, "tools": [entry]}


def test_shared_tool_gets_an_alias_named_after_its_client():
    from eurus.adapters.livekit.client_tools import parse_manifest

    parsed = parse_manifest(_shared_manifest(True))
    assert [n for n, _ in parsed.tools] == ["client_content_show"]
    [(alias, entry)] = parsed.shared
    assert alias == "client_eurus_desktop_content_show"
    assert entry["description"] == "(cliente eurus-desktop) Open a window"
    assert parsed.warnings == []


@pytest.mark.parametrize("value", [None, False])
def test_tool_without_shared_is_native_only(value):
    from eurus.adapters.livekit.client_tools import parse_manifest

    parsed = parse_manifest(_shared_manifest(value))
    assert parsed.shared == [] and parsed.warnings == []


def test_non_boolean_shared_is_native_with_a_warning():
    from eurus.adapters.livekit.client_tools import parse_manifest

    parsed = parse_manifest(_shared_manifest("yes"))
    assert parsed.shared == [] and len(parsed.tools) == 1
    assert any("client_content_show" in w and "shared" in w for w in parsed.warnings)


def test_shared_alias_follows_the_native_contexts_and_rules():
    from eurus.adapters.livekit.client_tools import parse_manifest

    manifest = _shared_manifest(True)
    manifest["tools"][0]["activates"] = [{"when": {"args.type": "pdf"}, "contexts": ["pdf"]}]
    manifest["tools"][0]["context"] = "pdf"
    parsed = parse_manifest(manifest, known_contexts=["pdf"])
    assert parsed.membership["pdf"] == {"client_content_show", "client_eurus_desktop_content_show"}
    assert {r.tool for _, r in parsed.rules} == parsed.membership["pdf"]


def test_shared_alias_without_client_block_uses_the_identity():
    from eurus.adapters.livekit.client_tools import parse_manifest

    manifest = _shared_manifest(True)
    del manifest["client"]
    parsed = parse_manifest(manifest, owner="phone-1")
    assert parsed.shared[0][0] == "client_phone_1_content_show"
