import os
import re
import shutil

import numpy as np
import pytest

from eurus.adapters import memory_index as mi
from eurus.adapters.note_files import NoteFiles
from eurus.adapters.task_file import TaskFiles
from eurus.tools import memory_search_tool as ms
from eurus.tools import memory_tool as mt
from eurus.tools import projects_tool as pt
from eurus.tools.notes import Notes

CONCEPTS = (("volumen", "disco", "datos"), ("puerto", "red"), ("pan", "harina"))


class FakeEmbedder:
    def __init__(self):
        self.texts = []

    def embed(self, texts):
        self.texts += texts
        found = [[float(any(w in t.lower() for w in words)) for words in CONCEPTS] for t in texts]
        return [[x / (sum(v) ** 0.5 or 1.0) for x in v] for v in found]

    @staticmethod
    def dot(query, stacked):
        return stacked @ np.asarray(query, dtype=np.float32)


def write(root, rel, text, day=1):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    os.utime(path, (day * 86400, day * 86400))
    return path


@pytest.fixture
def root(tmp_path, monkeypatch):
    root = tmp_path / "Bóveda"
    (root / ".obsidian").mkdir(parents=True)
    write(
        root,
        "Programación/Docker.md",
        "---\ntags: [contenedores]\n---\nVer [[Compose]].\n\n"
        "# Persistencia\nMonta un volumen con -v.\n\n"
        "```bash\n# Persistencia falsa\ndocker run -v x:/x\n```\n"
        "### Redes\nPublica el puerto con -p.\n",
    )
    write(root, "Programación/Compose.md", "Los servicios comparten una red interna.\n")
    write(root, "Cocina/Pan.md", "Harina, agua y sal.\n")
    write(
        root,
        "Proyectos/web/web.md",
        "---\nname: web\ntipo: proyecto\nestado: activo\ndescription: La web\ntags: [a]\n"
        "aliases:\n---\n## Materiales\n- [[Docker]]\n",
    )
    monkeypatch.setattr(ms.paths, "NOTES_INDEX_PATH", tmp_path / "notes.db")
    return root


@pytest.fixture
def notes(root):
    return Notes(root / "Proyectos", FakeEmbedder)


@pytest.mark.asyncio
async def test_a_section_is_found_by_meaning_with_its_heading(notes):
    best, _, meaning = await notes.search("¿dónde guardo los datos?", None, None, 1, 0)
    assert meaning
    assert best[0].source == "Programación/Docker.md"
    assert best[0].text.startswith("Docker › Persistencia\nMonta un volumen")
    assert "# Persistencia falsa" in best[0].text and "puerto" not in best[0].text


@pytest.mark.asyncio
async def test_the_links_bring_the_neighbours_that_answer_best(notes):
    best, near, _ = await notes.search("publicar un puerto con -p", None, None, 1, 2)
    assert [h.text.split("\n")[0] for h in best] == ["Docker › Redes"]
    assert [h.source for h in near] == ["Programación/Compose.md", "Proyectos/web/web.md"]


@pytest.mark.asyncio
async def test_only_the_notes_that_change_are_read_and_embedded_again(notes, root):
    await notes.search("pan", None, None, 1, 0)
    embedder = notes.index._embedder
    embedder.texts.clear()
    write(root, "Cocina/Pan.md", "Harina integral, agua y sal.\n", day=2)
    (root / "Programación/Compose.md").unlink()
    best, _, _ = await notes.search("harina integral", None, None, 3, 0)
    assert best[0].text == "Pan\nHarina integral, agua y sal."
    assert set(embedder.texts) == {"Pan\nHarina integral, agua y sal.", "harina integral"}
    assert notes.files.graph.neighbours("Programación/Docker.md") == ["Proyectos/web/web.md"]


@pytest.mark.asyncio
async def test_a_long_first_indexing_answers_by_words_without_waiting(notes, monkeypatch):
    monkeypatch.setattr(mi, "WORTH_WAITING_PIECES", 0)
    monkeypatch.setattr(mi, "VECTORS_WAIT_SECONDS", 60)
    monkeypatch.setattr(notes.index, "_embedder_factory", lambda: __import__("time").sleep(0.5))
    found = await ms.memory_search(None, "harina", notes=notes, where="notes")
    assert "«Pan» (Cocina/Pan.md)" in found and "Still indexing" in found


@pytest.mark.asyncio
async def test_memory_and_notes_answer_together_and_apart(notes, tmp_path, monkeypatch):
    monkeypatch.setattr(mt, "MEMORY_DIR", tmp_path / "memory")
    await mt.memory(None, "add", "archive", "La panadería vende harina los lunes")
    index = ms.open_index()
    both = await ms.memory_search(index, "harina", notes=notes)
    assert "panadería" in both and "note «Pan»" in both
    assert "note" not in await ms.memory_search(index, "harina", notes=notes, where="memory")
    assert "panadería" not in await ms.memory_search(index, "harina", notes=notes, where="notes")


@pytest.mark.asyncio
async def test_notes_of_a_period_and_a_note_whole(notes, root):
    write(root, "Nueva.md", "x", day=10)
    listed = await ms.memory_search(None, since="1970-01-05", notes=notes, where="notes")
    assert "«Nueva»" in listed and "«Pan»" not in listed
    whole = await ms.memory_search(None, notes=notes, note="[[docker]]")
    assert "Monta un volumen" in whole and "Linked with: Compose, web" in whole
    part = await ms.memory_search(None, notes=notes, note="Docker#redes")
    assert "Publica el puerto" in part and "volumen" not in part
    assert "No note is called" in await ms.memory_search(None, notes=notes, note="../secreto")


@pytest.mark.asyncio
async def test_a_new_note_of_the_active_card_is_plain_and_linked_from_it(root):
    files = NoteFiles(root / "Proyectos")
    said = await mt.add_note(files, "web", "Desplegar: paso a paso", "## Pasos\n1. Compila")
    assert (root / "Proyectos/web/Desplegar paso a paso.md").read_text() == "## Pasos\n1. Compila\n"
    assert "linked from the card web" in said
    card = (root / "Proyectos/web/web.md").read_text()
    assert card.endswith("## Materiales\n- [[Docker]]\n- [[Desplegar paso a paso]]\n")
    files.sources()
    assert "Proyectos/web/web.md" in files.graph.neighbours(
        "Proyectos/web/Desplegar paso a paso.md"
    )


@pytest.mark.asyncio
async def test_a_note_of_the_user_is_never_written_over(root):
    files, before = NoteFiles(root / "Proyectos"), (root / "Cocina/Pan.md").read_bytes()
    assert "already has a note" in await mt.add_note(files, None, "pan", "Otra cosa")
    assert (root / "Cocina/Pan.md").read_bytes() == before
    assert "note «Masa madre»" in await mt.add_note(files, None, "Masa madre", "Alimentar")
    assert (root / "Masa madre.md").read_text() == "Alimentar\n"
    assert "title" in await mt.add_note(files, None, "???", "x")
    assert "empty" in await mt.add_note(files, None, "Algo", " ")


@pytest.mark.asyncio
async def test_without_a_vault_the_notes_live_beside_the_cards(tmp_path):
    await mt.add_note(NoteFiles(tmp_path / "projects"), None, "Idea", "Algo")
    assert (tmp_path / "projects/general/Idea.md").read_text() == "Algo\n"


def test_a_card_edited_in_obsidian_is_still_a_card(root):
    projects = root / "Proyectos"
    [card] = pt.iter_cards(projects)
    assert card.name == "web" and TaskFiles(projects).projects() == ["general", "web"]
    task = TaskFiles(projects).add("web", "Probar")
    assert "tags:" in (projects / "web/web.md").read_text() and task.id == "probar"


@pytest.mark.asyncio
async def test_cards_moved_into_a_vault_keep_working(root, tmp_path):
    before, after = tmp_path / "projects", root / "Mis proyectos"
    await pt.project_action("create", "canal", field="personal", content="x", projects_dir=before)
    TaskFiles(before).add("canal", "Grabar")
    shutil.move(before, after)
    assert [c.path.name for c in pt.iter_cards(after)] == ["PROJECT.md"]
    TaskFiles(after).complete("canal", "grabar")
    await mt.add_note(NoteFiles(after), "canal", "Guion", "Empieza por el final")
    assert pt.load_card(after / "canal/PROJECT.md").sections["Materiales"] == "- [[Guion]]"
    files = NoteFiles(after)
    files.sources()
    assert files.graph.neighbours("Mis proyectos/canal/PROJECT.md") == [
        "Mis proyectos/canal/Guion.md"
    ]


@pytest.mark.asyncio
async def test_cards_created_in_a_vault_are_named_for_obsidian(root):
    projects = root / "Proyectos"
    await pt.project_action("create", "tesis", field="personal", content="x", projects_dir=projects)
    assert (projects / "tesis/tesis.md").exists()
    await pt.project_action(
        "patch", "web", section="Metas", content="Lanzar", projects_dir=projects
    )
    assert pt.load_card(projects / "web/web.md").meta["tags"] == ["a"]


@pytest.mark.asyncio
async def test_a_word_is_missing_only_if_no_place_searched_has_it(notes, tmp_path, monkeypatch):
    monkeypatch.setattr(mt, "MEMORY_DIR", tmp_path / "memory")
    await mt.memory(None, "add", "archive", "La panadería abre los lunes")
    index = ms.open_index()
    both = await ms.memory_search(index, "harina lunes zanahoria", notes=notes)
    assert "period: zanahoria." in both
    only_notes = await ms.memory_search(index, "harina lunes", notes=notes, where="notes")
    assert "period: lunes." in only_notes


@pytest.mark.asyncio
async def test_with_the_notes_off_only_those_of_the_projects_are_left(notes, root, monkeypatch):
    assert "«Pan»" in await ms.memory_search(None, "harina", notes=notes, where="notes")
    assert notes.index.status()["sources"] == 4
    read = []
    text = notes.files.text
    await notes.configure({"enabled": False})
    monkeypatch.setattr(type(notes.files), "text", lambda self, rel: read.append(rel) or text(rel))
    write(root, "Proyectos/web/Despliegue.md", "Compila con harina. Ver [[Docker]].\n")
    found = await ms.memory_search(None, "harina volumen red", notes=notes, where="notes")
    assert "«Despliegue»" in found and "«web»" in found
    assert not any(name in found for name in ("«Pan»", "«Docker»", "«Compose»"))
    assert {rel.split("/")[0] for rel in read} == {"Proyectos"}
    assert [s[0] for s in notes.index.sources_page(0, 9)] == [
        "Proyectos/web/Despliegue.md",
        "Proyectos/web/web.md",
    ]
    listed = await ms.memory_search(None, notes=notes, where="notes")
    assert "«Pan»" not in listed and "«web»" in listed
    assert "No note is called" in await ms.memory_search(None, notes=notes, note="Docker")
    assert "Linked with" not in await ms.memory_search(None, notes=notes, note="web")
    await mt.add_note(notes.files, None, "Suelta", "Algo")
    assert (root / "Proyectos/general/Suelta.md").exists()
    assert notes.status()["vault"] == str(root) and not notes.status()["enabled"]
    await notes.configure({"enabled": True})
    assert "«Pan»" in await ms.memory_search(None, "harina", notes=notes, where="notes")


@pytest.mark.asyncio
async def test_a_vault_apart_from_the_projects_adds_to_them(root, tmp_path):
    projects = tmp_path / "projects"
    write(projects, "canal/PROJECT.md", "---\nname: canal\n---\n[[Pan]] para grabar\n")
    notes = Notes(projects, FakeEmbedder)
    assert notes.status()["vault"] == "" and notes.status()["projects"] == str(projects)
    await notes.configure({"vault": str(root)})
    found = await ms.memory_search(None, "harina grabar", notes=notes, where="notes")
    assert "«Pan»" in found and "«canal»" in found
    assert "Pan" in await ms.memory_search(None, notes=notes, note="canal")
    status = notes.status()
    assert status["chosen"] and not status["projects_inside"] and status["indexed"] == 5
    await mt.add_note(notes.files, None, "Suelta", "Algo")
    assert (root / "Suelta.md").exists()
    await notes.configure({"vault": str(root), "enabled": False})
    assert [s[0] for s in notes.index.sources_page(0, 9)] == ["canal/PROJECT.md"]


@pytest.mark.parametrize("projects", ["Bóveda/Proyectos", "."])
def test_no_note_is_read_twice_when_one_folder_has_the_other(root, tmp_path, projects):
    files = NoteFiles(tmp_path / projects, str(root))
    found = [(files.root / rel).resolve() for rel in files.sources()]
    assert len(found) == len(set(found)) == 4


@pytest.mark.asyncio
async def test_a_chosen_vault_that_is_not_there_leaves_the_projects(root, tmp_path):
    notes = Notes(root / "Proyectos", FakeEmbedder, options={"vault": str(tmp_path / "Otra")})
    assert list(notes.files.sources()) == ["Proyectos/web/web.md"]
    assert notes.status()["vault"] == "" and notes.status()["chosen"]


def refs(found: str) -> dict[str, str]:
    """Note and heading («Docker.md» + the first line of the piece) → its number."""
    return {line: ref for ref, line in re.findall(r"^\[(n\d+) ·[^\n]*\n([^\n]*)", found, re.M)}


@pytest.mark.asyncio
async def test_a_source_is_the_text_of_the_note_and_a_link_to_its_section(notes, root):
    write(root, "Mi nota.md", "## Año 2027 & más\nUn pan de masa.\n## Año 2027 & más\nOtro pan.\n")
    found = await ms.memory_search(None, "pan harina", notes=notes, where="notes")
    assert "Mi nota › Año 2027 & más #2\nOtro pan." in found  # what the model reads is the same
    numbers = refs(found)
    [source] = notes.sources([numbers["Mi nota › Año 2027 & más #2"]])
    assert source == {
        "note": "Mi nota",
        "heading": "Año 2027 & más",
        "text": "Otro pan.",
        "link": "obsidian://open?vault=B%C3%B3veda&file=Mi%20nota"
        "%23A%C3%B1o%202027%20%26%20m%C3%A1s&paneType=tab",
    }
    ref = numbers["Mi nota › Año 2027 & más #2"]
    assert notes.sources([ref, ref, "n999", "x"]) == [source]


@pytest.mark.asyncio
async def test_a_source_leaves_out_what_the_index_added_and_cuts_a_long_one(notes, root):
    found = await ms.memory_search(None, "volumen contenedores", notes=notes, where="notes")
    [start] = notes.sources([refs(found)["Docker"]])
    assert (start["heading"], start["text"]) == ("", "Ver [[Compose]].")
    assert start["link"].endswith("file=Programaci%C3%B3n%2FDocker&paneType=tab")

    write(root, "Larga.md", "## Uno\n" + "pan " * 900 + "\n## Dos\nsal\n")
    whole = await ms.memory_search(None, notes=notes, note="Larga")
    ref = re.match(r"\[(n\d+)\]", whole)[1]
    [long] = notes.sources([ref])
    assert len(long["text"]) == 2000 and long["text"].endswith("…") and long["heading"] == ""
    [part] = notes.sources([f"{ref}#dos"])
    assert (part["heading"], part["text"]) == ("Dos", "sal")
    assert len(notes.sources([ref, *(f"{ref}#{h}" for h in ("Uno", "Dos"))])) == 3


@pytest.mark.asyncio
async def test_a_note_outside_a_vault_has_no_link(tmp_path):
    write(tmp_path, "projects/general/Idea.md", "Algo\n")
    notes = Notes(tmp_path / "projects", FakeEmbedder)
    ref = re.match(r"\[(n\d+)\]", notes.read("Idea"))[1]
    assert notes.sources([ref]) == [{"note": "Idea", "heading": "", "text": "Algo", "link": ""}]
