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
    monkeypatch.setattr(cf, "_early", [])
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


def test_title_is_the_first_phrase_and_survives(folder):
    cid = cf.start()
    cf.set_title("busca la  sesión de ayer")
    assert list(folder.iterdir()) == []  # a title alone leaves no file
    cf.note("ventana abierta: «Informe»")
    cf.set_title("otra cosa")
    cf.set_summary("Se buscó la sesión.")
    assert cf.listing()[0]["title"] == "busca la sesión de ayer"
    assert cf.summary(cid) == "Se buscó la sesión." and len(cf.events(cid)) == 1
    cf.start()
    cf.note("ventana cerrada: «Informe»")  # no words yet: no title
    assert {c["title"] for c in cf.listing()} == {"busca la sesión de ayer", ""}
    cf.start(cid)
    cf.note("b")
    assert "## Título\nbusca la sesión de ayer\n" in cf.read(cid)


def test_title_ignores_the_answer_to_a_resume_offer(folder):
    cf.start()
    cf.hold()
    cf.set_title("sí, dale")
    cf.release()
    cf.note("a")
    assert "## Título" not in cf.read(cf.current())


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


def test_opening_a_conversation_does_not_move_it_and_writing_in_it_does(folder, monkeypatch):
    clock = iter(range(1000, 2000))
    monkeypatch.setattr(cf.time, "time", lambda: next(clock))
    for cid in ("old", "new"):
        cf.start(cid)
        cf.message("user", cid)
    cf.start("old")
    cf.note("ventana abierta: «Informe»")
    cf.set_summary("resumen")
    cf.message("summary", "resumen")
    cf.message("assistant", "un aviso")
    assert [c["id"] for c in cf.listing()] == ["new", "old"]
    cf.message("user", "sigamos")
    assert [c["id"] for c in cf.listing()] == ["old", "new"]


def said(cid):
    return [(m["role"], m["text"]) for m in cf.messages(cid)]


def test_messages_are_kept_whole_from_the_first_user_words(folder):
    cid = cf.start()
    cf.message("assistant", "Hola, ¿qué hacemos?")
    assert list(folder.iterdir()) == []  # a greeting nobody answered
    cf.set_title("revisa el informe")
    cf.message("user", "revisa el informe")
    cf.message("assistant", "línea 1\nlínea 2 " + "x" * 20000)
    assert [r for r, _ in said(cid)] == ["assistant", "user", "assistant"]
    assert said(cid)[2][1].startswith("línea 1\nlínea 2") and len(said(cid)[2][1]) > 20000
    assert cf.listing()[0]["title"] == "revisa el informe" and cf.last()[0] == cid
    with (folder / f"{cid}.jsonl").open("a") as f:
        f.write('{"role": "us')  # cut by a crash
    assert len(said(cid)) == 3


def test_messages_wait_for_the_resume_offer(folder):
    cf.start("prev")
    cf.message("user", "uno")
    cf.start()
    cf.hold()
    cf.message("assistant", "¿seguimos?")
    cf.message("user", "sí")
    assert said("prev") == [("user", "uno")]
    cf.release("prev")
    assert [t for _, t in said("prev")] == ["uno", "¿seguimos?", "sí"]


def test_pruning_removes_the_messages_too(folder, monkeypatch):
    monkeypatch.setattr(cf, "KEEP", 1)
    cf.start("a")
    cf.message("user", "uno")
    os.utime(folder / "a.md", (1, 1))
    cf.start("b")
    cf.message("user", "dos")
    assert {p.name for p in folder.glob("*.*")} == {"b.md", "b.jsonl"}


def test_declined_offer_takes_its_title_from_the_answer(folder):
    cf.start()
    cf.hold()
    cf.message("assistant", "¿seguimos con lo de ayer?")
    cf.set_title("no, ayúdame con el correo")
    cf.message("user", "no, ayúdame con el correo")
    cf.release()
    assert "## Título\nno, ayúdame con el correo\n" in cf.read(cf.current())


def test_tool_calls_are_kept_with_their_details(folder):
    cid = cf.start()
    cf.message("user", "busca el clima")
    cf.tool("t1", "web_search", {"query": "clima"}, "completed", "x" * (cf.TOOL_OUTPUT_MAX + 5))
    cf.tool("t2", "get_time", {}, "failed", "boom")
    cf.message("assistant", "Hace sol.")
    saved = cf.messages(cid)
    assert [m["role"] for m in saved] == ["user", "tool", "tool", "assistant"]
    assert saved[1]["tool"]["name"] == "web_search"
    assert len(saved[1]["tool"]["output"]) == cf.TOOL_OUTPUT_MAX
    assert saved[2]["tool"] == {
        "id": "t2",
        "name": "get_time",
        "args": {},
        "status": "failed",
        "output": "boom",
    }


def test_beyond_keep_the_oldest_leave_the_list_but_not_the_disk(folder, monkeypatch):
    monkeypatch.setattr(cf, "KEEP", 1)
    cf.start("20260101-100000")
    cf.set_title("la primera")
    cf.message("user", "la primera")
    os.utime(folder / "20260101-100000.md", (1, 1))
    cf.start("20260102-100000")
    cf.message("user", "la segunda")
    assert [c["id"] for c in cf.listing()] == ["20260102-100000"]
    assert set(cf.saved()) == {"20260101-100000", "20260102-100000"}
    assert set(cf.saved(archived=False)) == {"20260102-100000"}
    assert cf.title("20260101-100000") == "la primera"
    assert [m["text"] for m in cf.messages("20260101-100000")] == ["la primera"]
    cf.forget("20260101-100000")
    assert set(cf.saved()) == {"20260102-100000"} and not list((folder / "archive").iterdir())
