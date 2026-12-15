"""Window snapshot, WindowState, targets and the per-turn note (add-window-layer D2, D6, D9)."""

import json
import logging
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from eurus.agent.windows import Window, WindowState, WindowType

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = json.loads((ROOT / "docs/window-snapshot.schema.json").read_text())
ALL = ["close", "focus", "resize", "move", "pin", "maximize"]
TYPES = {
    "content": WindowType("content", "contenido", "content"),
    "pdf": WindowType("pdf", "PDF", "pdf"),
    "acp": WindowType("acp", "panel de agente de código"),
    "specs": WindowType("specs", "Specs"),
}


def win(id_, type_, title="t", actions=ALL):
    return {
        "id": id_,
        "type": type_,
        "title": title,
        "actions": list(actions),
        "pinned": False,
        "maximized": False,
    }


def snap(rev, windows, active=None, epoch="e1"):
    return {"v": 1, "epoch": epoch, "rev": rev, "active": active, "windows": windows}


def state(*windows, active=None):
    s = WindowState()
    s.declare("d", TYPES)
    s.apply("d", snap(1, list(windows), active))
    return s


# ── 2.1 contract ─────────────────────────────────────────────────────────────


def test_example_snapshots_are_valid_and_the_worst_desktop_case_fits_in_8_kib():
    validator = Draft202012Validator(SCHEMA)
    mobile = json.loads((ROOT / "tests/fixtures/mobile_windows.json").read_text())
    title = "x" * 80
    worst = snap(
        1,
        [win(f"content-{i}", "pdf", title) for i in range(10)]
        + [win(f"{i:08x}-1c2d-4e5f-8a9b-0c1d2e3f4a5b", "acp", title) for i in range(10)]
        + [win(t, t, title) for t in ("specs", "settings", "config-graph")],
        "content-3",
        "1794592464557",
    )
    for document in (mobile, worst):
        assert list(validator.iter_errors(document)) == []
    assert len(json.dumps(worst, ensure_ascii=False).encode()) <= 8 * 1024


# ── 2.2 apply / forget / counts ──────────────────────────────────────────────


def test_revisions_epochs_and_forget():
    s = state(win("content-1", "pdf"))
    assert s.apply("d", snap(1, [])) is None  # same rev: discarded
    diff = s.apply("d", snap(2, [win("content-1", "pdf"), win("a", "acp")], "a"))
    assert [w.id for w in diff.opened] == ["a"] and diff.active_after == "a"
    assert s.apply("d", snap(1, [])) is None and len(s.windows("d")) == 2  # older rev
    diff = s.apply("d", snap(1, [win("specs", "specs")], epoch="e2"))  # restart
    assert {w.id for w in diff.closed} == {"content-1", "a"} and [w.id for w in diff.opened] == [
        "specs"
    ]
    diff = s.forget("d")
    assert [w.id for w in diff.closed] == ["specs"] and s.windows("d") == ()


def test_malformed_snapshot_warns_once_and_undeclared_types_are_ignored(caplog):
    s = state()
    with caplog.at_level(logging.WARNING):
        assert s.apply("d", '{"v": 1, "epoch": "e1", "rev": "x"}') is None
        assert s.apply("d", "{not json") is None
        s.apply("d", snap(5, [win("n", "note"), win("content-1", "content")]))
    assert [w.id for w in s.windows("d")] == ["content-1"]
    messages = [r.message for r in caplog.records]
    assert sum("invalid window snapshot" in m for m in messages) == 1
    assert sum("undeclared window type" in m for m in messages) == 1


def test_counts_include_declared_types_with_zero():
    s = state(win("content-1", "pdf"), win("content-2", "pdf"))
    assert s.counts("d") == {"content": 0, "pdf": 2, "acp": 0, "specs": 0}


# ── 2.3 resolve_target ───────────────────────────────────────────────────────

PDF_ONLY = frozenset({"pdf"})


@pytest.mark.parametrize(
    ("windows", "active", "window_id", "types", "action", "expected"),
    [
        ([win("p", "pdf")], None, "p", None, "close", "p"),
        ([win("p", "pdf")], None, "gone", None, "close", "unknown_window"),
        ([win("a", "acp")], None, "a", PDF_ONLY, None, "unknown_window"),
        ([win("p", "pdf", actions=["close"])], None, "p", None, "maximize", "action_not_allowed"),
        ([win("p", "pdf"), win("q", "pdf")], "q", None, PDF_ONLY, None, "q"),
        ([win("p", "pdf"), win("a", "acp")], "a", None, PDF_ONLY, None, "p"),
        (
            [win("p", "pdf"), win("q", "pdf"), win("a", "acp")],
            "a",
            None,
            PDF_ONLY,
            None,
            "window_required",
        ),
        ([], None, None, None, "close", "window_required"),
    ],
)
def test_resolve_target(windows, active, window_id, types, action, expected):
    result = state(*windows, active=active).resolve_target("d", window_id, types, action)
    assert (result.id if isinstance(result, Window) else result) == expected


# ── 2.4 note ─────────────────────────────────────────────────────────────────


def test_every_json_block_of_the_windows_document_is_valid():
    import re

    manifest_schema = json.loads((ROOT / "docs/client-manifest.schema.json").read_text())
    text = (ROOT / "docs/windows.md").read_text()
    blocks = re.findall(r"```json\n(.*?)```", text, re.S)
    assert len(blocks) == 2
    for block in blocks:
        document = json.loads(block)
        schema = SCHEMA if "epoch" in document else manifest_schema
        assert list(Draft202012Validator(schema).iter_errors(document)) == []
