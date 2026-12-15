"""Prompt blocks of the project cards: index, general, active card and guidance."""

from eurus.agent.prompts import ACTIVE_PROJECT_CAP, GENERAL_CAP, build_prompt
from eurus.config import paths

WITH_TOOL = {"project", "memory"}
WITHOUT_TOOL = {"memory"}


def prompt(tools=WITH_TOOL, **kwargs):
    text, blocks = build_prompt(tool_names=set(tools), **kwargs)
    return text, {b.name: b for b in blocks}


def test_without_a_folder_the_prompt_has_no_cards_blocks(tmp_path):
    text, blocks = prompt(projects_dir=tmp_path / "missing")
    assert "\n<available_projects>\n" not in text and "\n<active_project>\n" not in text
    assert not {"PROJECTS_INDEX", "GENERAL", "ACTIVE_PROJECT"} & set(blocks)


def test_index_lists_cards_after_the_skills_index_and_skips_closed(projects):
    (projects / "viejo").mkdir()
    (projects / "viejo" / "PROJECT.md").write_text(
        (projects / "tesis" / "PROJECT.md")
        .read_text()
        .replace("pausado", "cerrado")
        .replace("tesis", "viejo")
    )
    text, blocks = prompt(projects_dir=projects)
    index = blocks["PROJECTS_INDEX"]
    assert "- ingles (personal, activo)" in index.text and "viejo" not in index.text
    assert text.index("\n<available_skills>\n") < text.index("\n<available_projects>\n")
    assert index.layer == "stable" and index.source


def test_general_is_reread_and_reports_its_use(projects):
    (projects / "general.md").write_text("## Metas\nLeer más.", encoding="utf-8")
    _, blocks = prompt(projects_dir=projects)
    assert "Leer más." in blocks["GENERAL"].text and blocks["GENERAL"].cap == GENERAL_CAP
    (projects / "general.md").write_text("## Metas\nCorrer.", encoding="utf-8")
    _, blocks = prompt(projects_dir=projects)
    assert "Correr." in blocks["GENERAL"].text and "Leer" not in blocks["GENERAL"].text
    assert blocks["GENERAL"].used == len("## Metas\nCorrer.")


def test_active_card_block_has_source_used_and_cap(projects):
    text, blocks = prompt(projects_dir=projects, active_project="ingles")
    block = blocks["ACTIVE_PROJECT"]
    assert "\n<active_project>\n" in text and "Primera tarea de ingles" in block.text
    assert block.layer == "volatile" and block.cap == ACTIVE_PROJECT_CAP
    assert block.source.endswith("ingles/PROJECT.md") and 0 < block.used <= block.cap


def test_long_card_is_cut_at_the_end_keeping_tareas(projects):
    path = projects / "ingles" / "PROJECT.md"
    path.write_text(path.read_text() + "x" * 5000, encoding="utf-8")  # long Materiales
    _, blocks = prompt(projects_dir=projects, active_project="ingles")
    block = blocks["ACTIVE_PROJECT"]
    assert "Primera tarea de ingles" in block.text and "recortado" in block.text
    assert block.used <= ACTIVE_PROJECT_CAP


def test_guidance_only_with_the_project_tool(projects):
    with_tool, _ = prompt(WITH_TOOL, projects_dir=projects)
    without, blocks = prompt(WITHOUT_TOOL, projects_dir=projects)
    assert "Projects and goals" in with_tool
    assert "Projects and goals" not in without and "PROJECTS_INDEX" not in blocks


def test_resume_guidance_needs_a_saved_card_and_no_active_one(projects):
    text, _ = prompt(projects_dir=projects)
    assert "Last project card" not in text  # nothing saved
    paths.ACTIVE_PROJECT_PATH.write_text("ingles")
    text, _ = prompt(projects_dir=projects)
    assert "Last project card" in text and "`ingles`" in text
    text, _ = prompt(projects_dir=projects, active_project="ingles")
    assert "Last project card" not in text
    text, _ = prompt(WITHOUT_TOOL, projects_dir=projects)
    assert "Last project card" not in text
