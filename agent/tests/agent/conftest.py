import shutil

import pytest

from eurus.agent import prompts


@pytest.fixture(autouse=True)
def no_personal_memory(monkeypatch, tmp_path):
    """The prompt must not depend on the user's own (gitignored) memory files; only the
    tracked SOUL.md comes along. Prompt snapshots stay out of storage/traces too."""
    memory = tmp_path / "personal-free-memory"
    memory.mkdir()
    shutil.copy(prompts.MEMORY_DIR / "SOUL.md", memory / "SOUL.md")
    monkeypatch.setattr(prompts, "MEMORY_DIR", memory)
    monkeypatch.setattr(prompts, "TRACES_DIR", tmp_path / "traces")


CARD = """---
name: {name}
tipo: personal
estado: {estado}
description: {name} card
aliases: [{alias}]
---
## Ritmo
Semanal.
## Tareas
- Primera tarea de {name}
## Materiales
{extra}"""


@pytest.fixture
def projects(tmp_path):
    """A cards folder: `ingles` (activo), `tesis` (pausado), `blog-a` and `blog-b` (same alias)."""
    folder = tmp_path / "projects"
    folder.mkdir()
    for name, estado, alias in (
        ("ingles", "activo", "el curso"),
        ("tesis", "pausado", "la tesis"),
        ("blog-a", "activo", "el blog"),
        ("blog-b", "activo", "el blog"),
    ):
        text = CARD.format(name=name, estado=estado, alias=alias, extra="")
        (folder / name).mkdir()
        (folder / name / "PROJECT.md").write_text(text, encoding="utf-8")
    return folder
