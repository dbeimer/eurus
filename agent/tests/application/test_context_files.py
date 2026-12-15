import os

import pytest

from eurus.application import context_files as cf


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(cf, "DIR", tmp_path)
    monkeypatch.setattr(cf, "MAX_BYTES", 8192)
    monkeypatch.setattr(cf, "KEEP", 30)
    monkeypatch.setattr(cf, "_current", None)
    monkeypatch.setattr(cf, "_held", None)
    return tmp_path


def test_file_is_born_with_the_first_note_and_the_pointer_follows(folder):
    cid = cf.start()
    assert not (folder / f"{cid}.md").exists() and cf.last() is None
    cf.note("ventana abierta: «Informe.pdf» (pdf, content-3)")
    text = (folder / f"{cid}.md").read_text()
    assert text.startswith(f"# Conversación {cid}\n") and "## Eventos\n" in text
    assert cf.events() == [cf.events()[0]] and cf.events()[0][5:].startswith(" ventana abierta")
    assert cf.last()[0] == cid


def test_summary_replaces_the_previous_one_and_keeps_events(folder):
    cf.start("20261118-090000")
    cf.note("a")
    cf.set_summary("primero")
    cf.set_summary("segundo")
    assert cf.summary("20261118-090000") == "segundo"
    assert len(cf.events()) == 1


def test_empty_conversation_leaves_no_file(folder):
    cf.start()
    assert list(folder.iterdir()) == []


def test_resumed_conversation_keeps_its_file_and_pointer(folder):
    cf.start("20261117-100000")
    cf.note("a")
    cf.start()
    cf.note("b")
    cf.start("20261117-100000")
    assert cf.last()[0] == "20261117-100000"
    cf.note("c")
    assert len(cf.events("20261117-100000")) == 2


def test_held_lines_go_to_the_file_chosen_on_release(folder):
    cf.start("20261117-100000")
    cf.note("old")
    cf.hold()
    cf.note("while offered")
    assert len(cf.events("20261117-100000")) == 1
    cf.release("20261117-100000")
    assert [e[6:] for e in cf.events("20261117-100000")] == ["old", "while offered"]


def test_declined_offer_starts_a_new_file(folder):
    cf.start("20261117-100000")
    cf.note("old")
    cf.hold()
    cf.release()
    assert cf.current() != "20261117-100000"
    cf.note("new")
    assert cf.last()[0] == cf.current()


def test_oldest_events_are_dropped_to_fit(folder, monkeypatch):
    monkeypatch.setattr(cf, "MAX_BYTES", 300)
    cf.start("x")
    cf.set_summary("resumen corto")
    for i in range(40):
        cf.note(f"evento {i:02d}")
    text = (folder / "x.md").read_text()
    assert len(text.encode()) <= 300
    assert cf.summary("x") == "resumen corto"
    assert cf.events()[-1].endswith("evento 39") and not any("evento 00" in e for e in cf.events())


def test_long_summary_is_cut_at_the_end_and_no_events_remain(folder, monkeypatch):
    monkeypatch.setattr(cf, "MAX_BYTES", 200)
    cf.start("x")
    cf.note("evento")
    cf.set_summary("á" * 500)
    text = (folder / "x.md").read_text()
    assert len(text.encode()) <= 200 and cf.events() == []
    assert cf.summary("x").startswith("ááá")


def test_the_31st_file_removes_the_oldest(folder):
    for i in range(30):
        path = folder / f"2026111{i:02d}.md"
        path.write_text("# x\n")
        os.utime(path, (1000 + i, 1000 + i))
    cf.start("new")
    cf.note("a")
    names = {p.name for p in folder.glob("*.md")}
    assert len(names) == 30 and "202611100.md" not in names and "new.md" in names


def test_keep_zero_writes_nothing(folder, monkeypatch):
    monkeypatch.setattr(cf, "KEEP", 0)
    cf.start()
    cf.note("a")
    assert list(folder.iterdir()) == []


def test_listing_is_newest_first_and_marks_the_current(folder):
    import os

    cf.start("20260101-100000")
    cf.note("a")
    cf.set_summary("x" * 500)
    os.utime(folder / "20260101-100000.md", (1, 1))
    cf.start("20260102-100000")
    cf.note("b")
    assert [(c["id"], c["current"], c["events"]) for c in cf.listing()] == [
        ("20260102-100000", True, 1),
        ("20260101-100000", False, 1),
    ]
    assert len(cf.listing()[1]["summary"]) == 200
