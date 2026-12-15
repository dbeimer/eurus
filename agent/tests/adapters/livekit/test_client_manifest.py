"""Client manifest contract (add-client-context-protocol D1, D2)."""

import copy
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from eurus.adapters.livekit.client_tools import parse_manifest
from eurus.agent.contexts import CONTEXT_NAMES

ROOT = Path(__file__).resolve().parents[3]
SCHEMA = json.loads((ROOT / "docs/client-manifest.schema.json").read_text())
FIXTURES = ROOT / "tests/fixtures"


def load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


@pytest.mark.parametrize(
    "name", ["mobile_manifest.json", "desktop_manifest_legacy.json", "desktop_manifest.json"]
)
def test_fixtures_are_valid_against_the_schema(name):
    Draft202012Validator.check_schema(SCHEMA)
    errors = list(Draft202012Validator(SCHEMA).iter_errors(load(name)))
    assert errors == [], [e.message for e in errors]


def test_previous_manifest_gives_the_same_tools_and_no_warnings():
    manifest = load("desktop_manifest_legacy.json")
    parsed = parse_manifest(manifest, CONTEXT_NAMES)
    assert parsed.warnings == [] and not parsed.extended
    assert len(parsed.tools) == len(manifest["tools"])
    assert parsed.client is None and parsed.contexts == [] and parsed.rules == []


def tool(name, **extra):
    entry = {
        "namespace": "notes",
        "name": name,
        "description": "d",
        "rpc_method": "m",
        "input_schema": {"type": "object"},
    }
    return entry | extra


def test_each_invalid_entry_is_skipped_with_one_warning():
    manifest = {
        "contexts": [
            {"name": "Bad Name", "description": "x"},
            {"name": "pdf", "description": "mine"},
            {"name": "notes", "description": "Notas", "state": "notes_open"},
        ],
        "tools": [
            tool("a", context="notes"),
            tool("b", context=["notes", "pdf"]),
            tool("c", activates=[{"when": {"ok": True}, "contexts": ["ghost"]}]),
            tool("d", activates=[{"when": {"args.n": {"gt": 3}}, "contexts": ["notes"]}]),
            tool("e", releases=[{"when": {"code": "state_gone"}, "contexts": ["notes"]}]),
        ],
    }
    parsed = parse_manifest(manifest, CONTEXT_NAMES)
    assert len(parsed.warnings) == 4, parsed.warnings  # name, redefinition, ghost, operator
    assert [c.name for c in parsed.contexts] == ["notes"]
    assert parsed.contexts[0].state_key == "notes_open"
    assert [n for n, _ in parsed.tools] == [f"client_notes_{x}" for x in "abcde"]
    assert parsed.membership == {
        "notes": {"client_notes_a", "client_notes_b"},
        "pdf": {"client_notes_b"},  # a string and a list both work
    }
    assert [(kind, r.tool) for kind, r in parsed.rules] == [("releases", "client_notes_e")]
    assert parsed.extended


def test_unknown_client_type_is_kept_with_a_warning():
    manifest = copy.deepcopy(load("mobile_manifest.json"))
    manifest["client"]["form"] = "watch"
    parsed = parse_manifest(manifest, CONTEXT_NAMES)
    assert parsed.client["form"] == "watch" and len(parsed.warnings) == 1


def test_every_json_block_of_the_contract_document_is_a_valid_manifest():
    import re

    text = (ROOT / "docs/client-contexts.md").read_text()
    blocks = re.findall(r"```json\n(.*?)```", text, re.S)
    assert blocks
    for block in blocks:
        errors = list(Draft202012Validator(SCHEMA).iter_errors(json.loads(block)))
        assert errors == [], [e.message for e in errors]


# ─── window_types (add-window-layer D4) ──────────────────────────────────────


def test_window_types_link_contexts_to_their_derived_state_key():
    from eurus.agent.contexts import ContextRegistry, default_contexts

    manifest = {
        "contexts": [
            {"name": "notes", "description": "Notas", "state": "notes_open"},
            {"name": "files", "description": "Archivos", "state": "windows.file"},
        ],
        "window_types": [
            {"type": "pdf", "label": "PDF", "context": "pdf"},
            {"type": "note", "label": "nota", "context": "notes"},
            {"type": "file", "label": "archivo", "context": "files"},
            {"type": "draft", "label": "borrador", "context": "ghost"},
            {"type": "memo", "label": "memo", "context": "notes"},
        ],
        "tools": [tool("x", context=["notes", "pdf"], target="window")],
    }
    parsed = parse_manifest(manifest, CONTEXT_NAMES)
    assert len(parsed.warnings) == 3, parsed.warnings  # notes corrected, ghost, memo
    contexts = {c.name: c for c in parsed.contexts}
    assert contexts["notes"].state_key == "windows.note"
    assert contexts["files"].state_key == "windows.file"
    assert parsed.window_types["draft"].context is None
    assert parsed.window_types["memo"].context is None
    assert parsed.targets == {"client_notes_x": frozenset({"pdf", "note"})}
    registry = ContextRegistry()
    for context in default_contexts():
        registry.register(context)
    registry.contexts["pdf"].state_key = "pdf_open"  # whatever it was, the type decides
    registry.attach_client("d", parsed)
    assert registry.contexts["pdf"].state_key == "windows.pdf"


def test_manifest_without_window_types_parses_as_before():
    manifest = load("desktop_manifest_legacy.json")
    parsed = parse_manifest(manifest, CONTEXT_NAMES)
    assert parsed.window_types == {} and parsed.targets == {} and parsed.state_keys == {}
    assert parsed.warnings == []


def test_shared_tools_are_valid_and_get_their_alias():
    manifest = copy.deepcopy(load("mobile_manifest.json"))
    manifest["tools"][0]["shared"] = True
    assert list(Draft202012Validator(SCHEMA).iter_errors(manifest)) == []
    manifest["tools"][1]["shared"] = "yes"
    assert list(Draft202012Validator(SCHEMA).iter_errors(manifest)) != []
    parsed = parse_manifest(manifest, CONTEXT_NAMES)
    assert [name for name, _ in parsed.shared] == ["client_eurus_mobile_notes_open"]
    assert any("shared must be a boolean" in w for w in parsed.warnings)
