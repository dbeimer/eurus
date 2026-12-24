"""Project cards: reading, index, `general.md` and the tool's list/create/patch."""

import json
from unittest.mock import Mock

import pytest

from eurus.tools import projects_tool as pt

CARD = """---
name: {name}
tipo: {tipo}
estado: {estado}
description: {description}
{extra}---
## Ritmo
Semanal, lunes.
## Metas
Publicar un vídeo al mes.
## Contexto
Decidido: formato corto.
## Tareas
- Guion del vídeo 3
- Grabar
## Materiales
- [guiones](guiones/) cuando toque escribir
"""


def card(folder, name, tipo="personal", estado="activo", description="Una ficha", extra=""):
    text = CARD.format(name=name, tipo=tipo, estado=estado, description=description, extra=extra)
    path = pt.card_path(folder, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def folder(tmp_path):
    out = tmp_path / "projects"
    out.mkdir()
    return out


def test_valid_card_reads_identity_and_sections(folder):
    card(folder, "mi-canal", extra="aliases: [el canal, canal]\n")
    [c] = pt.iter_cards(folder)
    assert c.name == "mi-canal"
    assert c.meta["aliases"] == ["el canal", "canal"]
    assert c.sections["Tareas"] == "- Guion del vídeo 3\n- Grabar"
    assert set(c.sections) == set(pt.SECTIONS)  # every section has text in CARD


@pytest.mark.parametrize(
    "text",
    [
        "---\nname: [\n---\n## Tareas\n",  # invalid YAML
        "---\nname: rota\ndescription: x\n---\n",  # missing tipo / estado
        "---\nname: otra\ntipo: personal\nestado: activo\ndescription: x\n---\n",  # name≠file
        "---\nname: rota\ntipo: personal\nestado: activo\ndescription: x\nruta: /x\n---\n",
    ],
)
def test_invalid_card_is_skipped_with_a_warning_and_the_rest_survive(folder, monkeypatch, text):
    warning = Mock()
    monkeypatch.setattr(pt.logger, "warning", warning)
    (folder / "rota").mkdir()
    (folder / "rota" / pt.CARD_FILE).write_text(text, encoding="utf-8")
    card(folder, "sana")
    assert [c.name for c in pt.iter_cards(folder)] == ["sana"]
    assert warning.called


def test_index_omits_closed_and_general_and_is_empty_without_folder(folder, tmp_path):
    card(folder, "a", estado="activo", description="Activa")
    card(folder, "p", estado="pausado", description="Pausada", extra="aliases: [pe]\n")
    card(folder, "c", estado="cerrado", description="Cerrada")
    (folder / "general.md").write_text("## Metas\nDormir bien\n", encoding="utf-8")
    index = pt.build_projects_index(folder)
    assert index.splitlines() == [
        "- a (personal, activo): Activa",
        "- p (personal, pausado): Pausada · alias: pe",
    ]
    assert "- c (" in pt.build_projects_index(folder, closed=True)
    assert pt.build_projects_index(tmp_path / "missing") == ""
    assert pt.build_projects_index(folder.parent) == ""  # no cards in it


def test_general_sections_and_absence(folder):
    assert pt.load_general(folder) == {}
    (folder / "general.md").write_text("## Metas\nDormir bien\n## Tareas\n", encoding="utf-8")
    assert pt.load_general(folder) == {"Metas": "Dormir bien"}


def test_find_card_by_name_alias_and_ambiguity(folder):
    card(folder, "ingles", description="Inglés", extra="aliases: [el idioma, inglés]\n")
    card(folder, "canal", extra="aliases: [el idioma]\n")
    assert pt.find_card("Inglés", folder)[1].name == "ingles"
    assert pt.find_card("INGLES", folder)[1].name == "ingles"
    assert pt.find_card("el idioma", folder) == ("ambiguous", ["canal", "ingles"])
    assert pt.find_card("nada", folder) == ("unknown", None)


@pytest.mark.asyncio
async def test_create_writes_frontmatter_and_empty_sections(folder):
    out = json.loads(
        await pt.project_action(
            "create", "nuevo", field="proyecto", value="activo", content="Un proyecto",
            projects_dir=folder,
        )
    )  # fmt: skip
    assert out["ok"] and pt.card_path(folder, "nuevo").exists()
    [c] = pt.iter_cards(folder)
    assert c.meta == {
        "name": "nuevo",
        "tipo": "proyecto",
        "estado": "activo",
        "description": "Un proyecto",
    }
    assert c.sections == {}  # headings present, bodies empty
    assert all(f"## {t}" in pt.card_path(folder, "nuevo").read_text() for t in pt.SECTIONS)
    assert "- nuevo (proyecto, activo): Un proyecto" in pt.build_projects_index(folder)


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["Nuevo", "con espacio", "general", "existe"])
async def test_create_rejects_invalid_or_taken_names(folder, name):
    card(folder, "existe")
    before = sorted(p.name for p in folder.iterdir())
    out = json.loads(
        await pt.project_action("create", name, field="personal", content="x", projects_dir=folder)
    )
    assert out == {"ok": False, "code": "invalid_name", "name": name, "reason": out["reason"]}
    assert sorted(p.name for p in folder.iterdir()) == before


@pytest.mark.asyncio
async def test_patch_section_leaves_the_rest_intact(folder):
    path = card(folder, "ingles", extra="aliases: [idioma]\n")
    before = pt.load_card(path)
    out = json.loads(
        await pt.project_action(
            "patch", "ingles", section="Tareas", content="- Clase del jueves", projects_dir=folder
        )
    )
    assert out == {"ok": True, "name": "ingles", "section": "Tareas", "estado": "activo"}
    after = pt.load_card(path)
    assert after.meta == before.meta
    assert after.sections["Tareas"] == "- Clase del jueves"
    assert {k: v for k, v in after.sections.items() if k != "Tareas"} == {
        k: v for k, v in before.sections.items() if k != "Tareas"
    }


@pytest.mark.asyncio
async def test_patch_general_without_frontmatter(folder):
    (folder / "general.md").write_text("## Metas\nDormir bien\n## Tareas\n- x\n", encoding="utf-8")
    out = json.loads(
        await pt.project_action(
            "patch", "general", section="Metas", content="Dormir y leer", projects_dir=folder
        )
    )
    assert out["ok"]
    text = (folder / "general.md").read_text(encoding="utf-8")
    assert not text.startswith("---")
    assert pt.load_general(folder) == {"Metas": "Dormir y leer", "Tareas": "- x"}
    out = json.loads(
        await pt.project_action("patch", "general", field="estado", value="x", projects_dir=folder)
    )
    assert out["code"] == "invalid_value"


@pytest.mark.asyncio
async def test_patch_errors(folder):
    card(folder, "a")
    out = json.loads(await pt.project_action("patch", "zzz", section="Tareas", projects_dir=folder))
    assert out == {"ok": False, "code": "unknown_project", "name": "zzz", "available": ["a"]}
    out = json.loads(await pt.project_action("patch", "a", section="Otra", projects_dir=folder))
    assert out["code"] == "unknown_section"
    out = json.loads(
        await pt.project_action("patch", "a", field="ruta", value="/x", projects_dir=folder)
    )
    assert out["code"] == "invalid_value" and "ruta" in out["reason"]
    assert "ruta" not in pt.load_card(pt.card_path(folder, "a")).meta


@pytest.mark.asyncio
async def test_patch_field_closes_a_card_and_emits_events(folder, monkeypatch):
    events = []

    async def fake_emit(kind, payload):
        events.append((kind, payload))

    monkeypatch.setattr(pt, "emit", fake_emit)
    card(folder, "a")
    out = json.loads(
        await pt.project_action("patch", "a", field="estado", value="cerrado", projects_dir=folder)
    )
    assert out == {"ok": True, "name": "a", "field": "estado", "estado": "cerrado"}
    assert pt.build_projects_index(folder) == ""
    assert events == [("PROJECT_UPDATED", {"name": "a", "action": "patch", "field": "estado"})]
    assert "Una ficha" not in json.dumps(events)


def test_render_active_puts_tasks_first_and_cuts_at_the_cap(folder):
    path = card(folder, "a", tipo="proyecto", extra="ruta: ~/dev/a\n")
    c = pt.load_card(path)
    text = pt.render_active(c, 10_000)
    head = (
        f"a (proyecto, activo): Una ficha\nruta: ~/dev/a\nficha: {path}\n"
        f"carpeta: {path.parent}\n\n## Tareas\n"
    )
    assert text.startswith(head)
    assert text.index("## Tareas") < text.index("## Ritmo") < text.index("## Materiales")
    cap = 120 + 2 * len(str(path))  # the tmp path length varies
    cut = pt.render_active(c, cap)
    assert len(cut) <= cap and cut.endswith(f"[… recortado a {cap} chars]")
    assert "## Tareas\n- Guion del vídeo 3" in cut


def test_the_card_example_of_the_docs_parses(folder):
    from eurus.config import paths

    text = (paths.PROJECT_DIR / "docs/projects.md").read_text(encoding="utf-8")
    example = text.split("```markdown\n", 1)[1].split("```", 1)[0]
    path = pt.card_path(folder, "mi-canal")
    path.parent.mkdir(parents=True)
    path.write_text(example, encoding="utf-8")
    loaded = pt.load_card(path)
    assert loaded is not None and pt.validate_meta(loaded.meta, "mi-canal") is None
    assert loaded.sections["Tareas"].startswith("- Guion del vídeo 3")


@pytest.mark.asyncio
async def test_patching_tareas_cannot_drop_a_task_with_id(tmp_path):
    (tmp_path / "general.md").write_text("## Tareas\n- [ ] A · id: a\n- suelta\n")
    refused = json.loads(
        await pt.project_action(
            "patch", "general", section="Tareas", content="- suelta", projects_dir=tmp_path
        )
    )
    assert refused["code"] == "use_task_tool" and refused["lost"] == ["a"]
    assert "id: a" in (tmp_path / "general.md").read_text()
    kept = await pt.project_action(
        "patch", "general", section="Tareas", content="- [ ] B · id: a", projects_dir=tmp_path
    )
    assert json.loads(kept)["ok"]
