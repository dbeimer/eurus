import builtins
import os
import sys
from pathlib import Path

import pytest

from eurus.adapters.note_files import NoteFiles
from eurus.application import context_files
from eurus.config import paths
from eurus.tools import memory_tool

NOW, OLD = 1_790_000_000, 1_700_000_000


@pytest.fixture
def own_memory(monkeypatch):
    monkeypatch.syspath_prepend(Path(__file__).parents[2] / "evals/memory_search")
    monkeypatch.delitem(sys.modules, "own_memory", raising=False)
    import own_memory

    return own_memory


@pytest.fixture
def theirs(tmp_path, monkeypatch):
    """A memory with a recent and an old text in each place, and the projects out of the vault."""
    monkeypatch.setattr(memory_tool, "MEMORY_DIR", tmp_path / "theirs/memory")
    monkeypatch.setattr(context_files, "project_path", Path)
    for name, value in (("KEEP", 30), ("DIR", tmp_path / "theirs/conversations")):
        monkeypatch.setattr(context_files, name, value)
    for name in ("MEMORY_INDEX_PATH", "NOTES_INDEX_PATH", "COGNEE_DIR"):
        monkeypatch.setattr(paths, name, getattr(paths, name))
    written = {
        "memory/ARCHIVE.md": "# ARCHIVE\n- 2023-01-01: Viejo\n- 2026-09-20: Nuevo\n- Sin fecha\n",
        "conversations/new.md": "# Conversación new\n\n## Título\nHola\n",
        "conversations/new.jsonl": "",
        "conversations/archive/old.md": "# Conversación old\n",
        "vault/Ideas/Redes.md": "# Redes\nMisma red\n",
        "vault/Vieja.md": "Algo viejo\n",
        "projects/faro/PROJECT.md": "---\nname: faro\n---\nPedidos\n",
    }
    (tmp_path / "theirs/vault/.obsidian").mkdir(parents=True)
    for name, text in written.items():
        path = tmp_path / "theirs" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        at = OLD if "ld" in name or "Vieja" in name else NOW
        os.utime(path, (at, at))
    return tmp_path / "theirs"


def contents(folder: Path) -> dict[Path, tuple[str, int]]:
    return {
        path: (path.read_text(encoding="utf-8"), path.stat().st_mtime_ns)
        for path in folder.rglob("*")
        if path.is_file()
    }


def test_it_works_on_a_copy_of_what_is_recent(own_memory, theirs, tmp_path):
    before = contents(theirs)
    files = NoteFiles(theirs / "projects", str(theirs / "vault"))
    copied = own_memory.copy(tmp_path / "copy", files, NOW - 1_000_000, None)
    assert contents(theirs) == before
    assert [text for _, text in memory_tool.archived()] == ["Nuevo", "Sin fecha"]
    assert list(context_files.saved()) == ["new"]
    notes = NoteFiles(copied.projects, copied.notes["vault"]).sources()
    assert sorted(Path(name).name for name in notes) == ["PROJECT.md", "Redes.md"]
    assert all(
        path.is_relative_to(tmp_path / "copy") for path in (copied.projects, paths.COGNEE_DIR)
    )


@pytest.mark.parametrize("only, memory, notes", [("memory", 3, 0), ("notes", 0, 3)])
def test_only_one_of_the_searches(own_memory, theirs, tmp_path, only, memory, notes):
    files = NoteFiles(theirs / "projects", str(theirs / "vault"))
    copied = own_memory.copy(tmp_path / "copy", files, 0.0, only)
    assert len(memory_tool.archived()) == memory
    assert len(NoteFiles(copied.projects, copied.notes["vault"]).sources()) == notes


def test_only_a_yes_sends_something(own_memory, monkeypatch):
    monkeypatch.setenv(own_memory.KEY, "sk")
    for said, sends in (("s", True), ("Sí", True), ("", False), ("n", False)):
        monkeypatch.setattr(builtins, "input", lambda _, said=said: said)
        assert own_memory.agreed("¿Enviar?") is sends


def test_a_question_needs_its_answer_in_its_passage_and_not_in_itself(own_memory):
    passages = ["El contador es Nicanor Quispe"]
    written = [
        own_memory.Question(passage=number, question=question, answer=answer)
        for number, question, answer in (
            (0, "¿Quién lleva las cuentas?", "Nicanor Quispe"),
            (0, "¿Quién lleva las cuentas?", "Nicanor Flores"),
            (0, "¿Qué hace Nicanor Quispe?", "Nicanor Quispe"),
            (4, "¿Quién lleva las cuentas?", "Nicanor Quispe"),
        )
    ]
    assert [q["question"] for q in own_memory.checked(written, passages)] == [
        "¿Quién lleva las cuentas?"
    ]
