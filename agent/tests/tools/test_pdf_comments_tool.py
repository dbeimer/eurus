import json

import pytest

from eurus.tools.files_tool import FileError
from eurus.tools.pdf_comments_tool import (
    add_comment,
    comments_path,
    delete_comment,
    export_comments,
    list_comments,
    reply,
    set_status,
)


@pytest.fixture
def pdf(tmp_path):
    path = tmp_path / "docs" / "informe.pdf"
    path.parent.mkdir()
    path.write_bytes(b"%PDF-1.4")
    return path


def _roots(tmp_path):
    return [str(tmp_path / "docs")]


def _data(pdf):
    return json.loads(comments_path(pdf).read_text(encoding="utf-8"))


def test_three_anchor_types_ids_and_thread(pdf, tmp_path):
    roots = _roots(tmp_path)
    selection = {"type": "text", "quote": "dura 4 meses", "prefix": "La ", "suffix": " desde"}
    add_comment(str(pdf), 7, selection, "correction", "Pidió margen", "dura 5 meses", "user", roots)
    add_comment(
        str(pdf),
        7,
        '{"type": "image", "index": 1}',
        "correction",
        "Mejor imagen",
        "",
        "assistant",
        roots,
    )
    add_comment(
        str(pdf),
        9,
        {"type": "region", "text": "Fase Contenido"},
        "comment",
        "Tabla",
        "",
        "user",
        roots,
    )
    data = _data(pdf)
    assert data["pdf"] == "informe.pdf" and "applied" in data["about"]
    assert [c["id"] for c in data["comments"]] == ["c1", "c2", "c3"]
    first = data["comments"][0]
    assert first["anchor"] == selection and first["proposal"] == "dura 5 meses"
    assert data["comments"][1]["thread"][0]["author"] == "assistant"

    delete_comment(str(pdf), "c3", roots)
    add_comment(
        str(pdf),
        2,
        {"type": "region", "rect": [0, 0, 0.5, 0.5]},
        "comment",
        "zona",
        "",
        "user",
        roots,
    )
    assert [c["id"] for c in _data(pdf)["comments"]] == ["c1", "c2", "c4"]

    reply(str(pdf), "c1", "Cambiado en la p. 7", "agent", roots)
    set_status(str(pdf), "c1", "applied", roots)
    c1 = _data(pdf)["comments"][0]
    assert [e["author"] for e in c1["thread"]] == ["user", "agent"] and c1["status"] == "applied"


def test_bad_input_writes_nothing(pdf, tmp_path):
    roots = _roots(tmp_path)
    for anchor in (
        {"type": "text", "quote": " "},
        {"type": "image", "index": 0},
        {"type": "region"},
        {"type": "region", "rect": [0, 0, 2, 1]},
        "no es json",
    ):
        with pytest.raises(FileError):
            add_comment(str(pdf), 1, anchor, "comment", "x", "", "user", roots)
    with pytest.raises(FileError):
        add_comment(str(pdf), 1, {"type": "image", "index": 1}, "nota", "x", "", "user", roots)
    with pytest.raises(FileError):
        add_comment(str(pdf), 1, {"type": "image", "index": 1}, "comment", " ", "", "user", roots)
    assert not comments_path(pdf).exists()


def test_broken_file_and_outside_roots_are_left_alone(pdf, tmp_path):
    comments_path(pdf).write_text("{ roto", encoding="utf-8")
    with pytest.raises(FileError):
        add_comment(
            str(pdf), 1, {"type": "image", "index": 1}, "comment", "x", "", "user", _roots(tmp_path)
        )
    assert comments_path(pdf).read_text(encoding="utf-8") == "{ roto"
    other = tmp_path / "otro"
    other.mkdir()
    with pytest.raises(FileError):
        list_comments(str(pdf), [str(other)])


def test_list_filters_and_long_lists_go_through_offload(pdf, tmp_path):
    roots = _roots(tmp_path)
    assert "no comments" in list_comments(str(pdf), roots)
    add_comment(str(pdf), 3, {"type": "text", "quote": "q"}, "comment", "nota", "", "user", roots)
    assert "c1 · p. 3 · comment · open" in list_comments(str(pdf), roots)
    assert "no applied comments" in list_comments(str(pdf), roots, "applied")
    add_comment(
        str(pdf), 4, {"type": "text", "quote": "x" * 3000}, "comment", "n", "", "user", roots
    )
    assert "[ref r" in list_comments(str(pdf), roots)


def test_export_writes_markdown_and_refuses_existing(pdf, tmp_path):
    roots = _roots(tmp_path)
    with pytest.raises(FileError):
        export_comments(str(pdf), str(pdf.parent / "vacio.md"), roots)
    add_comment(
        str(pdf), 2, {"type": "text", "quote": "q"}, "correction", "n", "nuevo", "user", roots
    )
    dest = pdf.parent / "salida.md"
    export_comments(str(pdf), str(dest), roots)
    out = dest.read_text(encoding="utf-8")
    assert out.startswith("# Comentarios de informe.pdf") and "Propuesta: nuevo" in out
    with pytest.raises(FileError):
        export_comments(str(pdf), str(dest), roots)
    export_comments(str(pdf), str(dest), roots, overwrite=True)
