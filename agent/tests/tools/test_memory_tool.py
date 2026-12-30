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
    assert (folder / "MEMORY.md").read_text() == before
    assert mt.archived()[0][1] == "Usa pnpm"
    assert "MEMORY is full" in await run("move", "archive", old_text="pnpm", to="memory")
    assert mt.archived()[0][1] == "Usa pnpm"


@pytest.mark.asyncio
async def test_a_full_user_block_sends_the_new_fact_to_the_archive(folder):
    (folder / "USER.md").write_text("- " + "x" * mt.USER_MEMORY_CAP + "\n")
    before = (folder / "USER.md").read_text()
    out = await run("add", "user", "Alérgico al maní")
    assert "USER is full" in out and "replace" in out
    assert (folder / "USER.md").read_text() == before
    assert mt.archived()[0][1] == "Alérgico al maní"


@pytest.mark.asyncio
async def test_the_archive_is_the_default_target(folder):
    await mt.memory(None, "add", content="El taller abre a las 9")
    assert mt.archived()[0][1] == "El taller abre a las 9"
    assert not (folder / "USER.md").exists() and not (folder / "MEMORY.md").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("target", ["user", "memory"])
async def test_long_use_never_grows_what_is_always_loaded(target):
    texts = [f"Dato {i} de uso prolongado, con algo de detalle" for i in range(300)]
    for text in texts:
        await run("add", target, text)
        assert mt._chars(mt._entries(target)) <= mt.CAPS[target]
    kept = {*mt._entries(target), *(entry for _, entry in mt.archived())}
    assert mt._entries(target) and set(texts) <= kept


@pytest.mark.asyncio
async def test_replace_keeps_the_limit_but_lets_an_overgrown_block_shrink(folder):
    (folder / "USER.md").write_text(f"- Vive en Lima\n- {'x' * mt.USER_MEMORY_CAP * 8}\n")
    before = (folder / "USER.md").read_text()
    assert "USER is full" in await run("replace", "user", "Vive en Lima, cerca del mar", "Lima")
    assert (folder / "USER.md").read_text() == before
    assert "Updated" in await run("replace", "user", "En Lima", "Lima")
    assert "Updated" in await run("replace", "user", "corto", "xxx")
    assert mt._entries("user") == ["En Lima", "corto"]
    assert "Updated" in await run("replace", "user", "Vive en Lima,\n cerca del mar", "En Lima")
    assert mt._entries("user") == ["Vive en Lima, cerca del mar", "corto"]


@pytest.mark.asyncio
async def test_replace_changes_the_whole_entry_and_only_one(folder):
    for content in ("Le gusta el té verde", "Le gusta el té negro"):
        await run("add", "user", content)
    assert "2 entries" in await run("replace", "user", "Toma café", "té")
    await run("replace", "user", "Toma café", "té negro")
    assert mt._entries("user") == ["Le gusta el té verde", "Toma café"]
    await run("add", "archive", "2026-03-01: Vendió el auto")
    await run("replace", "archive", "Vendió la moto", "auto")
    assert mt._entries("archive") == ["2026-03-01: Vendió la moto"]


@pytest.mark.asyncio
async def test_move_and_remove_take_several_at_once(folder):
    for content in ("Usa pnpm", "El servidor es alfa", "Prefiere tablas"):
        await run("add", "memory", content)
    out = await run("move", "memory", old_text=["pnpm", "alfa", "no está"])
    assert "Moved 2 entries to ARCHIVE" in out and "Couldn't find 'no está'" in out
    assert mt._entries("memory") == ["Prefiere tablas"]
    assert [entry for _, entry in mt.archived()] == ["Usa pnpm", "El servidor es alfa"]
    assert await run("remove", "archive", old_text=["pnpm", "alfa"]) == "Removed 2."
    assert mt._entries("archive") == []


@pytest.mark.asyncio
async def test_review_lists_what_could_leave_and_changes_nothing(folder):
    long = [f"Detalle {i} " + "muy largo " * 40 for i in range(6)]
    (folder / "USER.md").write_text("".join(f"- {e}\n" for e in ["Se llama Ana", *long]))
    await run("add", "memory", "Usa pnpm")
    before = {f.name: f.read_text() for f in folder.iterdir()}
    out = await run("review", "archive")
    assert f"USER: {mt._chars(mt._entries('user'))} of {mt.USER_MEMORY_CAP}" in out
    assert "MEMORY: 8 of 2200 characters. Nothing to move." in out
    assert "Se llama Ana" not in out and ("muy largo " * 40).strip() not in out
    ids = [line.split('"')[1] for line in out.splitlines() if line.startswith("  - id")]
    assert len(ids) == 3
    assert {f.name: f.read_text() for f in folder.iterdir()} == before
    assert "Moved 3 entries" in await run("move", "user", old_text=ids)
    assert mt._chars(mt._entries("user")) <= mt.USER_MEMORY_CAP


@pytest.mark.asyncio
async def test_move_keeps_the_entry_in_one_place(folder):
    await run("add", "memory", "El servidor es alfa")
    await run("move", "memory", old_text="alfa")
    assert mt._entries("memory") == []
    assert mt._entries("archive") == [f"{TODAY}: El servidor es alfa"]
    await run("move", "archive", old_text="alfa", to="user")
    assert mt._entries("archive") == [] and mt._entries("user") == ["El servidor es alfa"]
    assert "between two" in await run("move", "user", old_text="alfa", to="user")


@pytest.mark.asyncio
async def test_an_ambiguous_text_changes_nothing(folder):
    for content in ("Le gusta el té verde", "Le gusta el té negro"):
        await run("add", "user", content)
    for action in ("remove", "move"):
        assert "2 entries" in await run(action, "user", old_text="té")
    assert len(mt._entries("user")) == 2
    assert await run("remove", "user", old_text="té negro") == "Removed."
    assert mt._entries("user") == ["Le gusta el té verde"]


@pytest.mark.asyncio
async def test_files_of_an_older_eurus_still_work(folder):
    (folder / "USER.md").write_text("# USER\n- Name: Ana\n- Role: dev\n")
    await run("replace", "user", "Role: lead", "Role: dev")
    await run("add", "user", "Vive en Lima")
    assert (folder / "USER.md").read_text() == "# USER\n- Name: Ana\n- Role: lead\n- Vive en Lima\n"
