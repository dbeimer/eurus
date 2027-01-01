"""Aliases, with the user's yes, for the notes that a search missed (docs/notes.md)."""

import json

import pytest

from eurus.adapters.note_files import NoteFiles, with_aliases
from eurus.tools import memory_search_tool as ms
from eurus.tools.markdown_docs import parse_frontmatter
from eurus.tools.notes import Notes
from eurus.tools.skills_tool import note_user_turn
from tests.tools.test_notes import write

QUERY = "aprendizaje automático"
PATH = "Cursos/Learning path.md"
OFFER = "action='alias'"
GOOD = "Aprendizaje automático\nRuta de estudio"


@pytest.fixture
def root(tmp_path, monkeypatch):
    root = tmp_path / "Bóveda"
    (root / ".obsidian").mkdir(parents=True)
    for n in range(8):
        more = " ".join(f"ejemplo{n}{i}" for i in range(20))
        text = f"Aprendizaje automático, parte {n}: {more}.\n"
        write(root, f"Apuntes/Tema {n}.md", text)
    write(root, PATH, "---\ntags: [ml]\n---\nRegresión, redes y evaluación.\n## Libros\nUno.\n")
    write(root, "Otros/Repetida.md", "Una.\n")
    write(root, "Más/Repetida.md", "Dos.\n")
    write(root, "Proyectos/web/web.md", "---\ntipo: proyecto\n---\nLa web.\n")
    monkeypatch.setattr(ms.paths, "NOTES_INDEX_PATH", tmp_path / "notes.db")
    monkeypatch.setattr(ms.paths, "NOTE_ALIASES_PATH", tmp_path / "note_aliases.jsonl")
    note_user_turn()
    return root


@pytest.fixture
def notes(root):
    return Notes(root / "Proyectos")


def logged(root):
    lines = (root.parent / "note_aliases.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


async def search(notes, query=QUERY, **dates):
    return await ms.memory_search(None, query, notes=notes, where="notes", **dates)


async def read(notes, note="Learning path"):
    return await ms.memory_search(None, notes=notes, note=note)


@pytest.mark.asyncio
async def test_a_note_read_whole_that_the_search_missed_is_offered(notes):
    assert "Learning path" not in await search(notes)
    whole = await read(notes)
    assert OFFER in whole and f"title='{PATH}'" in whole and QUERY in whole


@pytest.mark.asyncio
async def test_nothing_is_offered_in_the_other_cases(notes):
    assert OFFER not in await read(notes)  # no search
    await search(notes, since="1970-01-01")
    assert OFFER not in await read(notes)  # the dates may have left it out
    await search(notes)
    assert OFFER not in await read(notes, "web")  # the card of a project
    assert OFFER not in await read(notes, "Learning path#Libros")  # only a section
    await search(notes, "regresión")
    assert OFFER not in await read(notes)  # one of the searches showed it
    note_user_turn()
    await search(notes)
    note_user_turn()
    assert OFFER not in await read(notes)  # a search of another turn


@pytest.mark.asyncio
async def test_after_the_yes_the_same_search_finds_it_and_nothing_else_changes(notes, root):
    path = root / PATH
    before = path.stat()
    await search(notes)
    await read(notes)
    note_user_turn()  # the yes
    assert "now shows" in await notes.add_aliases(PATH, GOOD)
    assert path.read_text(encoding="utf-8") == (
        "---\ntags: [ml]\naliases:\n  - Aprendizaje automático\n  - Ruta de estudio\n---\n"
        "Regresión, redes y evaluación.\n## Libros\nUno.\n"
    )
    assert (path.stat().st_mtime_ns, path.stat().st_mode) == (before.st_mtime_ns, before.st_mode)
    assert "Learning path" in await search(notes)
    [done] = logged(root)
    assert (done["outcome"], done["before"]) == ("kept", None) and done["after"] <= 5
    assert OFFER not in await read(notes)


@pytest.mark.asyncio
async def test_what_does_not_help_is_undone_and_not_offered_again(notes, root):
    path = root / PATH
    before, stat = path.read_bytes(), path.stat()
    await search(notes)
    await read(notes)
    poor = "Un aprendizaje " + " ".join(f"palabra{n}" for n in range(40))
    assert "left as it was" in await notes.add_aliases(PATH, poor)
    assert path.read_bytes() == before and path.stat().st_mtime_ns == stat.st_mtime_ns
    [done] = logged(root)
    assert done["outcome"] == "undone" and done["after"] > 5
    await search(notes)
    assert OFFER not in await read(notes)


@pytest.mark.asyncio
async def test_a_no_changes_nothing_and_is_remembered(notes, root):
    before = (root / PATH).read_bytes()
    await search(notes)
    await read(notes)
    await notes.add_aliases(PATH, "")
    assert (root / PATH).read_bytes() == before and logged(root)[0]["outcome"] == "declined"
    note_user_turn()
    await search(notes)
    assert OFFER not in await read(Notes(root / "Proyectos"))
    assert OFFER not in await read(notes)


@pytest.mark.asyncio
async def test_the_user_may_say_later_which_note_it_was(notes):
    assert "no recent search" in await notes.add_aliases(PATH, GOOD)
    await search(notes)
    note_user_turn()
    assert "now shows" in await notes.add_aliases("Learning path", GOOD)


@pytest.mark.asyncio
async def test_an_interruption_or_an_edit_never_loses_the_note(notes, root, monkeypatch):
    path, place = root / PATH, notes._place
    before = path.read_bytes()
    await search(notes)
    await read(notes)
    calls = []

    async def interrupted(asked, rel):
        calls.append(rel)
        if len(calls) == 2:
            raise KeyboardInterrupt
        return await place(asked, rel)

    monkeypatch.setattr(notes, "_place", interrupted)
    with pytest.raises(KeyboardInterrupt):
        await notes.add_aliases(PATH, GOOD)
    assert path.read_bytes() == before

    undo = notes.files.add_aliases(PATH, ["Otro"])
    path.write_text("Lo que escribí yo", encoding="utf-8")
    assert undo() is False and path.read_text(encoding="utf-8") == "Lo que escribí yo"


@pytest.mark.asyncio
async def test_a_search_fixed_before_that_stops_working_is_told(notes, root):
    await search(notes)
    assert "now shows" in await notes.add_aliases(PATH, GOOD)
    write(root, PATH, "Regresión.\n", day=3)  # the user took the aliases away
    note_user_turn()
    await search(notes)
    said = await notes.add_aliases("Otros/Repetida.md", "Aprendizaje automático")
    assert "now shows" in said and f"«{QUERY}» → «Learning path»" in said


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("title", "names", "why"),
    [
        ("Repetida", "Aprendizaje", "Give the path of one"),
        ("../fuera", "Aprendizaje", "0 notes"),
        (PATH, "Aprendizaje\na\nb\nc", "at most"),
        (PATH, "Ruta de estudio", "words of the search"),
        (PATH, "Aprendizaje\naprendizaje", "repeated"),
        (PATH, "Aprendizaje\nTema 1", "title of another note"),
        (PATH, "Aprendizaje\nLearning path", "already its title"),
        ("Apuntes/Tema 0.md", "Aprendizaje", "already shows"),
    ],
)
async def test_it_is_not_written_when_it_should_not(notes, root, title, names, why):
    before = {p: p.read_bytes() for p in root.rglob("*.md")}
    await search(notes)
    notes._missed["Apuntes/Tema 0.md"] = notes._asked[0]
    assert why in await notes.add_aliases(title, names)
    assert {p: p.read_bytes() for p in root.rglob("*.md")} == before


@pytest.mark.parametrize(
    ("text", "written"),
    [
        ("Hola\n", "---\naliases:\n  - N\n---\nHola\n"),
        ("", "---\naliases:\n  - N\n---\n"),
        ("Hola\r\n", "---\r\naliases:\r\n  - N\r\n---\r\nHola\r\n"),
        ("---\n---\nHola", "---\naliases:\n  - N\n---\nHola"),
        ("---\na: 1 # c\n---\n\nHola", "---\na: 1 # c\naliases:\n  - N\n---\n\nHola"),
        (
            "---\naliases:\n- x\n- 'y'\n\na: 1\n---\nH",
            "---\naliases:\n- x\n- 'y'\n- N\n\na: 1\n---\nH",
        ),
        (
            "---\r\naliases:\r\n    - x # c\r\na: 1\r\n---\r\nH",
            "---\r\naliases:\r\n    - x # c\r\n    - N\r\na: 1\r\n---\r\nH",
        ),
        (
            "---\naliases: [x, 2024]\na: 1\n---\n",
            "---\naliases:\n  - x\n  - 2024\n  - N\na: 1\n---\n",
        ),
        ("---\naliases: x\n---\nH", "---\naliases:\n  - x\n  - N\n---\nH"),
        ("---\naliases:\na: 1\n---\nH", "---\naliases:\n  - N\na: 1\n---\nH"),
        ("---\naliases: []\n---\nH", "---\naliases:\n  - N\n---\nH"),
        ("---\na: |\n  uno\n  dos\n---\nH", "---\na: |\n  uno\n  dos\naliases:\n  - N\n---\nH"),
    ],
)
def test_only_the_aliases_change(text, written):
    assert with_aliases(text, ["N"]) == written


@pytest.mark.parametrize(
    "text",
    [
        "---\na: [1\n---\nH",
        "---\nsin cierre\n",
        "---\n- lista\n---\nH",
        "---\n{a: 1}\n---\nH",
        "---\naliases: a\naliases: b\n---\nH",
        "\ufeff---\na: 1\n---\nH",
        "---\naliases: [n]\n---\nH",
    ],
)
def test_broken_properties_and_a_repeated_alias_are_not_written(text):
    with pytest.raises(ValueError):
        with_aliases(text, ["N"])


def test_an_alias_with_yaml_signs_stays_whole():
    names = ["C#: dudas", "- uno", "«ñ» 🎓", "true", "[[x]]"]
    assert parse_frontmatter(with_aliases("H", names))[0] == {"aliases": names}


def test_a_note_outside_the_ones_read_or_linked_from_elsewhere_is_not_written(root, tmp_path):
    outside = write(tmp_path, "fuera.md", "Mía\n")
    (root / "Enlace.md").symlink_to(outside)
    files = NoteFiles(root / "Proyectos")
    files.sources()
    for rel in ("../fuera.md", "Enlace.md"):
        with pytest.raises(ValueError):
            files.add_aliases(rel, ["N"])
    assert outside.read_text() == "Mía\n"
