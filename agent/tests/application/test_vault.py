import json

import pytest

from eurus.application import vault


def write(root, rel, text="x"):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def root(tmp_path):
    (tmp_path / "Bóveda" / ".obsidian").mkdir(parents=True)
    return tmp_path / "Bóveda"


def test_the_vault_is_found_from_the_cards_folder(root, tmp_path):
    assert vault.vault_of(root / "Proyectos") == root
    assert vault.vault_of(tmp_path) is None


def test_new_cards_of_a_vault_take_their_own_name_and_old_ones_stay(root, tmp_path):
    projects = root / "Proyectos"
    assert vault.card_file(projects, "web") == projects / "web/web.md"
    assert vault.card_file(tmp_path, "web") == tmp_path / "web/PROJECT.md"
    old = write(projects, "canal/PROJECT.md")
    write(projects, "canal/canal.md", "---\ntipo: personal\n---\n")
    assert vault.card_file(projects, "canal") == old


def test_a_note_named_like_its_folder_is_no_card(root):
    projects = root / "Proyectos"
    write(projects, "web/web.md", "# Web\ntipo: nada\n")
    assert vault.card_file(projects, "web").name == "PROJECT.md"
    assert vault.card_names(projects) == []


def test_scan_leaves_out_what_is_not_a_note_to_look_up(root):
    projects = root / "Proyectos"
    for rel in (
        "Docker.md",
        "Proyectos/web/web.md",
        "Proyectos/web/Idea.md",
        "Proyectos/web/hechas.md",
        "Proyectos/web/tareas/login/plan.md",
        ".trash/Vieja.md",
        "Plantillas/Diaria.md",
        "Privado/Diario.md",
        "Clientes/Borrador 2.md",
        "Dibujo.excalidraw.md",
        "foto.png",
    ):
        write(root, rel)
    write(root, "Enorme.md", "x" * (vault.MAX_NOTE_BYTES + 1))
    write(root, ".obsidian/templates.json", json.dumps({"folder": "Plantillas"}))
    write(
        root,
        ".obsidian/app.json",
        json.dumps({"userIgnoreFilters": ["Privado/", r"/borrador \d+/"]}),
    )
    assert sorted(vault.scan(root, projects)) == [
        "Docker.md",
        "Proyectos/web/Idea.md",
        "Proyectos/web/web.md",
    ]


def test_an_exclusion_that_cannot_be_read_hides_everything(root):
    write(root, "Docker.md")
    write(root, ".obsidian/app.json", json.dumps({"userIgnoreFilters": ["/(?<x>a)(/"]}))
    assert vault.scan(root, root) == {}


def test_new_notes_go_where_obsidian_puts_them(root):
    assert vault.new_note_folder(root) == root
    chosen = {"newFileLocation": "folder", "newFileFolderPath": "Entrada"}
    write(root, ".obsidian/app.json", json.dumps(chosen))
    assert vault.new_note_folder(root) == root / "Entrada"
    write(root, ".obsidian/app.json", json.dumps({**chosen, "newFileFolderPath": "../fuera"}))
    assert vault.new_note_folder(root) == root


def test_file_names_hold_no_path_nor_link_characters():
    assert vault.file_name("Docker: ¿qué/cómo? [v2] #1") == "Docker ¿qué cómo v2 1"
    assert vault.file_name("../../etc/passwd") == "etc passwd"
    assert vault.file_name(" ??? ") == ""


def test_links_of_both_kinds():
    text = (
        "Ver [[Docker]], [[Redes/Puertos#Lista|los puertos]], ![[Esquema]] y\n"
        "| [[Tabla\\|t]] | [otra](Notas/La%20otra.md#x) [una](<Con espacio.md>)\n"
        "[web](https://a.b/c.md) [pdf](x.pdf)"
    )
    assert vault.links(text) == [
        "Docker",
        "Redes/Puertos",
        "Esquema",
        "Tabla",
        "Notas/La otra.md",
        "Con espacio.md",
    ]


def test_links_resolve_like_in_obsidian():
    graph = vault.NoteGraph(
        {
            "Índice.md": ["docker", "Redes/Puertos", "No existe"],
            "Docker.md": [],
            "Redes/Puertos.md": ["../Docker.md"],
            "Viejo/Redes/Puertos.md": ["Puertos"],
            "Viejo/Redes/Nota.md": ["Puertos"],
            "Proyectos/canal/PROJECT.md": ["Docker"],
        }
    )
    assert graph.neighbours("Índice.md") == ["Docker.md", "Redes/Puertos.md"]
    assert graph.neighbours("Docker.md") == [
        "Índice.md",
        "Redes/Puertos.md",
        "Proyectos/canal/PROJECT.md",
    ]
    assert graph.neighbours("Viejo/Redes/Nota.md") == ["Viejo/Redes/Puertos.md"]
    assert graph.resolve("canal") == "Proyectos/canal/PROJECT.md"
    assert graph.resolve("Otra/Puertos") is None
