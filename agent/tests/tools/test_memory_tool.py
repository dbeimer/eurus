"""`memory`: two levels, a limit on what is loaded and nothing lost on the way."""

from datetime import date

import pytest

from eurus.tools import memory_tool as mt

TODAY = date.today().isoformat()


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(mt, "MEMORY_DIR", tmp_path)
    return tmp_path


async def run(action, target, content="", old_text="", to="archive"):
    return await mt.memory(None, action, target, content, old_text, to)


@pytest.mark.asyncio
async def test_archive_entries_carry_their_day(folder):
    await run("add", "archive", "El taller\nabre a las 9")
    await run("add", "archive", "2026-03-01: Vendió el auto")
    text = (folder / "ARCHIVE.md").read_text()
    assert text == f"# ARCHIVE\n- {TODAY}: El taller abre a las 9\n- 2026-03-01: Vendió el auto\n"
    assert [e for _, e in mt.archived()] == ["El taller abre a las 9", "Vendió el auto"]
    assert "Already" in await run("add", "archive", "Vendió el auto")


@pytest.mark.asyncio
async def test_a_note_that_does_not_fit_goes_to_the_archive(folder):
    (folder / "MEMORY.md").write_text("# MEMORY\n- " + "x" * mt.GLOBAL_MEMORY_CAP + "\n")
    before = (folder / "MEMORY.md").read_text()
    assert "MEMORY is full" in await run("add", "memory", "Usa pnpm")
    assert (folder / "MEMORY.md").read_text() == before  # what was there stays
    assert mt.archived()[0][1] == "Usa pnpm"
    assert "MEMORY is full" in await run("move", "archive", old_text="pnpm", to="memory")
    assert mt.archived()[0][1] == "Usa pnpm"


@pytest.mark.asyncio
async def test_the_user_block_is_never_refused_only_warned(folder):
    (folder / "USER.md").write_text("- " + "x" * mt.USER_MEMORY_CAP + "\n")
    out = await run("add", "user", "Alérgico al maní")
    assert "always travels whole" in out
    assert "- Alérgico al maní\n" in (folder / "USER.md").read_text()
    assert not (folder / "ARCHIVE.md").exists()


@pytest.mark.asyncio
async def test_move_keeps_the_entry_in_one_place(folder):
    await run("add", "memory", "El servidor es alfa")
    await run("move", "memory", old_text="alfa")
    assert mt._list_entries("memory") == []
    assert mt._list_entries("archive") == [f"{TODAY}: El servidor es alfa"]
    await run("move", "archive", old_text="alfa", to="user")
    assert mt._list_entries("archive") == [] and mt._list_entries("user") == ["El servidor es alfa"]
    assert "between two" in await run("move", "user", old_text="alfa", to="user")


@pytest.mark.asyncio
async def test_an_ambiguous_text_changes_nothing(folder):
    for content in ("Le gusta el té verde", "Le gusta el té negro"):
        await run("add", "user", content)
    for action in ("remove", "move"):
        assert "2 entries" in await run(action, "user", old_text="té")
    assert len(mt._list_entries("user")) == 2
    assert await run("remove", "user", old_text="té negro") == "Removed."
    assert mt._list_entries("user") == ["Le gusta el té verde"]


@pytest.mark.asyncio
async def test_files_of_an_older_eurus_still_work(folder):
    (folder / "USER.md").write_text("# USER\n- Name: Ana\n- Role: dev\n")
    await run("replace", "user", "Role: lead", "Role: dev")
    await run("add", "user", "Vive en Lima")
    assert (folder / "USER.md").read_text() == "# USER\n- Name: Ana\n- Role: lead\n- Vive en Lima\n"
