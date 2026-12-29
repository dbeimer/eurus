import os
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
async def test_a_word_is_unsaid_only_if_neither_memory_nor_notes_have_it(
    notes, tmp_path, monkeypatch
):
    monkeypatch.setattr(mt, "MEMORY_DIR", tmp_path / "memory")
    await mt.memory(None, "add", "archive", "La panadería abre los lunes")
    index = ms.open_index()
    both = await ms.memory_search(index, "harina panadería Forjandi", notes=notes)
    assert "of the period: Forjandi." in both
    alone = await ms.memory_search(index, "harina panadería", notes=notes, where="notes")
    assert "of the period: panadería." in alone
