"""Tool Colector (add-shared-client-tools): what the model sees per speaker."""

import base64
import gzip
import json

from eurus.adapters.livekit.shared_tools import ATTRIBUTE_LIMIT, SharedCatalog, catalog_entry


def entry(name, owner="eurus-desktop", identity="desktop"):
    return {"name": name, "owner": owner, "ownerIdentity": identity}


def two_clients():
    catalog = SharedCatalog()
    catalog.offer(
        "desktop",
        "eurus-desktop",
        native=["d-acp", "d-show"],
        shared=[(entry("client_eurus_desktop_content_show"), "d-show-alias")],
    )
    catalog.offer(
        "phone",
        "eurus-ios",
        native=["p-clip"],
        shared=[(entry("client_eurus_ios_clipboard_read", "eurus-ios", "phone"), "p-clip-alias")],
    )
    return catalog


def test_speaker_sees_its_natives_and_not_the_others():
    catalog = two_clients()
    assert catalog.visible_for("phone") == ["p-clip"]
    assert catalog.visible_for("desktop") == ["d-acp", "d-show"]


def test_enabled_shared_tool_is_visible_to_the_speaker_only():
    catalog = two_clients()
    assert (
        catalog.enable("phone", json.dumps({"tools": ["client_eurus_desktop_content_show"]}))
        is None
    )
    assert catalog.visible_for("phone") == ["p-clip", "d-show-alias"]
    assert catalog.visible_for("desktop") == ["d-acp", "d-show"]


def test_unknown_names_are_ignored_and_unreadable_counts_as_empty():
    catalog = two_clients()
    assert catalog.enable("phone", json.dumps({"tools": ["client_gone_x"]})) is None
    assert catalog.visible_for("phone") == ["p-clip"]
    assert "unreadable" in catalog.enable("phone", "{not json")
    assert catalog.visible_for("phone") == ["p-clip"]


def test_withdraw_removes_the_owner_tools_from_catalog_and_speaker():
    catalog = two_clients()
    catalog.enable("phone", json.dumps({"tools": ["client_eurus_desktop_content_show"]}))
    catalog.withdraw("desktop")
    assert catalog.visible_for("phone") == ["p-clip"]
    assert [e["name"] for e in catalog.catalog()["tools"]] == ["client_eurus_ios_clipboard_read"]


def test_unknown_speaker_sees_every_native_tool_as_before_sharing():
    catalog = two_clients()
    assert catalog.visible_for(None) == ["d-acp", "d-show", "p-clip"]
    assert catalog.speaker(None) == "desktop"
    assert catalog.speaker("phone") == "phone"


def test_catalog_document_and_its_compression():
    catalog = two_clients()
    assert json.loads(catalog.encoded())["tools"][0]["owner"] == "eurus-desktop"
    assert SharedCatalog().encoded() == '{"tools":[]}'
    big = SharedCatalog()
    big.offer("x", "x", [], [(entry(f"t{i}", "x" * 300), None) for i in range(80)])
    encoded = big.encoded()
    assert len(json.dumps(big.catalog())) > ATTRIBUTE_LIMIT
    assert json.loads(gzip.decompress(base64.b64decode(encoded)))["tools"][0]["name"] == "t0"


def test_catalog_entry_drops_the_owner_prefix_from_the_description():
    tool = {"namespace": "content", "name": "show", "description": "(cliente d) Open"}
    assert catalog_entry("client_d_content_show", "d", "desktop", tool) == {
        "name": "client_d_content_show",
        "owner": "d",
        "ownerIdentity": "desktop",
        "namespace": "content",
        "tool": "show",
        "description": "Open",
    }
