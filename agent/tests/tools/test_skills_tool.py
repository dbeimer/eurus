import json
import shutil
from unittest.mock import Mock

import pytest

from eurus.agent.prompts import build_instructions
from eurus.tools import skills_tool


@pytest.mark.parametrize(
    "frontmatter",
    ["- item", "42", "plain text", "true", "false", "0", "[]", "''", "name: ["],
)
def test_invalid_frontmatter_preserves_content_and_warns(monkeypatch, frontmatter):
    warning = Mock()
    monkeypatch.setattr(skills_tool.logger, "warning", warning)
    content = f"---\n{frontmatter}\n---\n# Instructions\nDo something.\n"

    assert skills_tool._parse_frontmatter(content) == ({}, content)
    warning.assert_called_once()


def test_valid_frontmatter_preserves_metadata_and_body():
    content = "---\nname: example\ndescription: Useful skill\ncategory: tools\n---\n# Body\n"

    assert skills_tool._parse_frontmatter(content) == (
        {"name": "example", "description": "Useful skill", "category": "tools"},
        "# Body\n",
    )


@pytest.mark.parametrize("frontmatter", ["", "null", "{}"])
def test_empty_frontmatter_preserves_body(frontmatter):
    content = f"---\n{frontmatter}\n---\n# Body\n"

    assert skills_tool._parse_frontmatter(content) == ({}, "# Body\n")


@pytest.mark.parametrize("content", ["# Body\n", "---\nname: unfinished\n"])
def test_missing_frontmatter_preserves_document(content):
    assert skills_tool._parse_frontmatter(content) == ({}, content)


@pytest.mark.parametrize("frontmatter", ["- item", "42", "false", "[]", "name: [", "null"])
def test_discovery_and_prompt_include_valid_and_invalid_skills(monkeypatch, tmp_path, frontmatter):
    monkeypatch.setattr(skills_tool, "SKILLS_DIR", tmp_path)
    valid = tmp_path / "valid-skill"
    valid.mkdir()
    (valid / "SKILL.md").write_text(
        "---\nname: valid-name\ndescription: Useful skill\ncategory: tools\n---\n# Body\n",
        encoding="utf-8",
    )
    invalid = tmp_path / "invalid-skill"
    invalid.mkdir()
    (invalid / "SKILL.md").write_text(
        f"---\n{frontmatter}\n---\n# Instructions\n", encoding="utf-8"
    )

    discovered = {skill["_folder"]: skill for skill in skills_tool._iter_skills()}

    assert set(discovered) == {"valid-skill", "invalid-skill"}
    assert discovered["valid-skill"]["name"] == "valid-name"
    assert discovered["valid-skill"]["description"] == "Useful skill"
    assert discovered["valid-skill"]["category"] == "tools"
    assert discovered["invalid-skill"]["name"] == "invalid-skill"
    assert discovered["invalid-skill"]["description"] == "(no description)"
    index = skills_tool.build_skills_index()
    assert "valid-skill: Useful skill" in index
    assert "invalid-skill: (no description)" in index
    assert index in build_instructions()


# ─── Archivos de apoyo y skill_run ────────────────────────────────────────────


@pytest.fixture
def skill(monkeypatch, tmp_path):
    monkeypatch.setattr(skills_tool, "SKILLS_DIR", tmp_path / "skills")
    monkeypatch.setattr(skills_tool, "SKILL_APPROVALS_PATH", tmp_path / "approvals.json")
    monkeypatch.setattr(skills_tool, "_user_turns", 0)
    monkeypatch.setattr(skills_tool, "_asked", {})
    d = tmp_path / "skills" / "demo"
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text("---\nname: demo\ndescription: d\n---\n# Body\n", encoding="utf-8")
    return d


async def write(file_path, content="print('hi')\n"):
    return await skills_tool.skill_manage(None, "write_file", "demo", content, file_path=file_path)


async def run(script, **kw):
    return await skills_tool.skill_run(None, "demo", script, **kw)


@pytest.mark.asyncio
async def test_write_file_creates_executable_and_view_lists_it(skill):
    assert "Wrote" in await write("scripts/x.py")
    assert (skill / "scripts/x.py").stat().st_mode & 0o111
    await write("references/api.md", "# api\n")
    view = await skills_tool.skill_view(None, "demo")
    assert "scripts/x.py (" in view and "references/api.md (" in view
    assert "print('hi')" not in view
    assert "# api" in await skills_tool.skill_view(None, "demo", "references/api.md")
    assert "Invalid" in await skills_tool.skill_view(None, "demo", "../SKILL.md")


@pytest.mark.asyncio
async def test_write_file_rejects_bad_paths_and_limits(skill, tmp_path):
    for bad in ("../x", "/tmp/x", "notes/x", "scripts/../../x", "SKILL.md"):
        assert "Cannot write" in await write(bad), bad
    (skill / "scripts").mkdir()
    (skill / "scripts/link.py").symlink_to(tmp_path / "outside.py")
    assert "symbolic" in await write("scripts/link.py")
    assert not (tmp_path / "outside.py").exists()
    assert "Cannot write" in await write("scripts/big.py", "x" * 200_001)
    for i in range(50):
        assert "Wrote" in await write(f"assets/{i}.txt", "x"), i
    assert "already has 50" in await write("assets/extra.txt", "x")
    assert "Wrote" in await write("assets/0.txt", "y")  # rewriting an existing one is fine
    assert "Removed" in await skills_tool.skill_manage(
        None, "remove_file", "demo", file_path="assets/0.txt"
    )


@pytest.mark.asyncio
async def test_delete_removes_whole_folder(skill):
    await write("scripts/x.py")
    await skills_tool.skill_manage(None, "delete", "demo")
    assert not skill.exists()


@pytest.mark.asyncio
async def test_run_python_shell_exit_code_and_literal_args(skill):
    await write("scripts/ok.py", "import sys\nprint('out', *sys.argv[1:])\n")
    await write("scripts/bad.sh", "echo boom\nexit 1\n")
    out = await run("ok.py", args=["; rm -rf x"])
    assert out.startswith("exit code: 0") and "out ; rm -rf x" in out
    out = await run("scripts/bad.sh")
    assert out.startswith("exit code: 1") and "boom" in out


@pytest.mark.asyncio
async def test_run_timeout_not_found_and_changed_script(skill):
    await write("scripts/slow.sh", "sleep 5\n")
    assert json.loads(await run("slow.sh", timeout=1))["error"] == "timeout"
    missing = json.loads(await run("nope.py"))
    assert missing["error"] == "not_found" and missing["available"] == ["slow.sh"]
    (skill / "scripts/slow.sh").write_text("echo changed\n")  # edited outside Eurus
    assert json.loads(await run("slow.sh"))["error"] == "needs_approval"


@pytest.mark.asyncio
async def test_approved_needs_a_user_turn_in_between(skill):
    (skill / "scripts").mkdir()
    (skill / "scripts/new.sh").write_text("echo hello\n")
    assert json.loads(await run("new.sh"))["error"] == "needs_approval"
    assert json.loads(await run("new.sh", approved=True))["error"] == "needs_approval"
    skills_tool.note_user_turn()
    assert "hello" in await run("new.sh", approved=True)
    assert "hello" in await run("new.sh")  # remembered, no new approval


@pytest.mark.skipif(shutil.which("uv") is None, reason="needs uv")
@pytest.mark.asyncio
async def test_run_python_with_inline_dependency(skill):
    header = '# /// script\n# dependencies = ["rich"]\n# ///\n'
    await write("scripts/dep.py", header + "import rich\nprint('rich', rich.__name__)\n")
    out = await run("dep.py", timeout=120)
    if "No solution found" in out or "Failed to fetch" in out:
        pytest.skip("no network")
    assert "exit code: 0" in out and "rich rich" in out


def test_guidance_uses_the_exact_tool_names():
    from eurus.agent.guidance import SKILLS_GUIDANCE

    for name in ("skill_build", "skill_run", "skill_manage", "write_file", "client_content_show"):
        assert name in SKILLS_GUIDANCE
