"""
Skills tool — agentskills.io / Eurus compatible.

Cada skill es una carpeta con un SKILL.md que tiene YAML frontmatter:

    ---
    name: skill-name
    description: One-line description shown in the index
    category: optional-category
    tags: [tag1, tag2]
    version: "1.0"
    tools: [mcp_cua_driver_click, mcp_cua_driver_get_*]   # opcional: se publican al cargarla
    ---

    # Skill Title

    ## When to use
    ...

    ## Steps
    1. ...

Progressive disclosure:
- skills_list / build_skills_index → solo metadata del frontmatter (cacheable, ligero)
- skill_view → contenido completo (markdown debajo del frontmatter)
- skill_manage → crear / editar / patch / borrar skills (patrón unificado tipo memory),
  y escribir / borrar archivos de apoyo (scripts/, references/, assets/)
- skill_run → ejecuta un script de scripts/ (uv run --script o bash), con aprobación por hash
"""

import asyncio
import hashlib
import json
import os
import re
import shutil
from pathlib import Path
from typing import Literal

from livekit.agents import RunContext

from eurus.adapters.observability.logging import logger
from eurus.application import event_types as ET
from eurus.application.events import emit
from eurus.config import paths
from eurus.config.paths import SKILL_APPROVALS_PATH, SKILLS_DIR
from eurus.tools.markdown_docs import (
    MAX_NAME_LENGTH,
    VALID_NAME_RE,
    load_metadata,
    parse_frontmatter,
    validate_name,
)
from eurus.tools.recall_tool import offload

# Límites — espejo de Eurus original, ajustados para voz
MAX_DESCRIPTION_LENGTH = 1024
MAX_SKILL_CONTENT_CHARS = 50_000  # más estricto que Eurus (100k) porque voz

# Archivos de apoyo (convención Agent Skills)
SUPPORT_DIRS = ("scripts", "references", "assets")
MAX_FILE_BYTES = 200_000
MAX_FILES = 50
RUN_TIMEOUT, RUN_TIMEOUT_MAX = 120, 600
GENERATED_CLIENT = "eurus_tools.py"  # written beside a script by the code mode; never listed


# ─── Frontmatter parsing (shared with project cards: markdown_docs) ───────────


def _parse_frontmatter(content: str) -> tuple[dict, str]:
    return parse_frontmatter(content, "Skill")


def _load_skill_metadata(skill_dir: Path) -> dict | None:
    """Lee el frontmatter de un skill. Retorna None si no existe SKILL.md."""
    meta = load_metadata(skill_dir / "SKILL.md", ("name", "description"), "Skill")
    if meta is None:
        return None
    meta.pop("_missing", None)
    meta.setdefault("name", skill_dir.name)
    meta.setdefault("description", "(no description)")
    return meta


def _iter_skills() -> list[dict]:
    """Devuelve lista de metadata de todos los skills disponibles (recursivo, así soporta \
categorías como subcarpetas)."""
    if not SKILLS_DIR.exists():
        return []

    skills = []
    for skill_md in sorted(SKILLS_DIR.rglob("SKILL.md")):
        d = skill_md.parent
        meta = _load_skill_metadata(d)
        if meta:
            meta["_folder"] = d.name
            meta["_path"] = d
            skills.append(meta)
    return skills


def skills_off() -> set[str]:
    """Skills the user switched off in the client: out of the index, and not loadable."""
    try:
        return set(json.loads(paths.SKILLS_OFF_PATH.read_text()))
    except (OSError, ValueError):
        return set()


def set_skill(name: str, enabled: bool) -> bool:
    """Switch a skill on or off (`skillSet` RPC). False: no skill has that folder name."""
    if _find_skill(name) is None:
        return False
    off = skills_off() - {name} if enabled else skills_off() | {name}
    paths.SKILLS_OFF_PATH.parent.mkdir(parents=True, exist_ok=True)
    paths.SKILLS_OFF_PATH.write_text(json.dumps(sorted(off)))
    return True


def skills_state() -> list[dict]:
    """Every skill for the client's list: `[{name, category, description, off}]`."""
    off = skills_off()
    return [
        {
            "name": s["_folder"],
            "category": s.get("category", "uncategorized"),
            "description": s["description"],
            "off": s["_folder"] in off,
        }
        for s in _iter_skills()
    ]


def _listed() -> list[dict]:
    """The skills Eurus is told about: all but the ones switched off."""
    off = skills_off()
    return [s for s in _iter_skills() if s["_folder"] not in off]


def link_skills(root: Path) -> None:
    links = root / "skills"
    for folder in (links, root / ".claude-plugin", root / ".agents"):
        folder.mkdir(parents=True, exist_ok=True)
    (root / ".claude-plugin/plugin.json").write_text('{"name": "eurus", "version": "1.0.0"}')
    agents = root / ".agents/skills"
    if not agents.is_symlink():
        agents.symlink_to("../skills")
    wanted = {s["_folder"]: s["_path"].resolve() for s in _listed()}
    for link in links.iterdir():
        if link.is_symlink() and wanted.get(link.name) != link.readlink():
            link.unlink()
    for name, path in wanted.items():
        if not (links / name).is_symlink():
            (links / name).symlink_to(path)


def _find_skill(name: str) -> Path | None:
    """Localiza la carpeta de un skill por nombre exacto de carpeta."""
    for s in _iter_skills():
        if s["_folder"] == name:
            return s["_path"]
    return None


# ─── Validación ───────────────────────────────────────────────────────────────


def _validate_name(name: str) -> str | None:
    return validate_name(name, "Skill")


def _validate_category(category: str | None) -> str | None:
    if not category:
        return None
    if "/" in category or "\\" in category:
        return f"Invalid category '{category}'. Single directory name only."
    if len(category) > MAX_NAME_LENGTH:
        return f"Category exceeds {MAX_NAME_LENGTH} characters."
    if not VALID_NAME_RE.match(category):
        return f"Invalid category '{category}'. lowercase letters/digits/-_. only."
    return None


def _validate_frontmatter(content: str) -> str | None:
    if not content.strip():
        return "Content cannot be empty."
    if not content.startswith("---"):
        return "SKILL.md must start with YAML frontmatter ('---'). See existing skills for format."

    end_match = re.search(r"\n---\s*\n", content[3:])
    if not end_match:
        return "SKILL.md frontmatter is not closed. Add a closing '---' line."

    yaml_content = content[3 : end_match.start() + 3]

    try:
        import yaml

        parsed = yaml.safe_load(yaml_content)
    except Exception as e:
        return f"YAML frontmatter parse error: {e}"

    if not isinstance(parsed, dict):
        return "Frontmatter must be a YAML mapping (key: value)."

    if "name" not in parsed:
        return "Frontmatter must include 'name'."
    if "description" not in parsed:
        return "Frontmatter must include 'description'."
    if len(str(parsed["description"])) > MAX_DESCRIPTION_LENGTH:
        return f"Description exceeds {MAX_DESCRIPTION_LENGTH} characters."

    body = content[end_match.end() + 3 :].strip()
    if not body:
        return "SKILL.md must have content after the frontmatter (the actual instructions)."

    return None


def _validate_content_size(content: str) -> str | None:
    if len(content) > MAX_SKILL_CONTENT_CHARS:
        return (
            f"SKILL.md content is {len(content):,} chars "
            f"(limit: {MAX_SKILL_CONTENT_CHARS:,}). Trim it down for a voice context."
        )
    return None


def _resolve_skill_dir(name: str, category: str | None = None) -> Path:
    if category:
        return SKILLS_DIR / category / name
    return SKILLS_DIR / name


# ─── Acciones internas ────────────────────────────────────────────────────────


async def _do_create(name: str, content: str, category: str | None) -> str:
    err = (
        _validate_name(name)
        or _validate_category(category)
        or _validate_frontmatter(content)
        or _validate_content_size(content)
    )
    if err:
        return f"Cannot create skill: {err}"

    if _find_skill(name):
        return f"A skill named '{name}' already exists. Use action='edit' or pick a different name."

    skill_dir = _resolve_skill_dir(name, category)
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(content, encoding="utf-8")

    await emit(ET.SKILL_CREATED, {"skill": name, "category": category, "size": len(content)})
    logger.info("skill_manage create | name={} category={} chars={}", name, category, len(content))
    return f"Skill '{name}' created. It'll appear in the skills index next session."


async def _do_edit(name: str, content: str) -> str:
    err = _validate_frontmatter(content) or _validate_content_size(content)
    if err:
        return f"Cannot edit skill: {err}"

    skill_dir = _find_skill(name)
    if not skill_dir:
        return f"Skill '{name}' not found. Use skills_list to see what's available."

    (skill_dir / "SKILL.md").write_text(content, encoding="utf-8")
    await emit(ET.SKILL_EDITED, {"skill": name, "size": len(content)})
    logger.info("skill_manage edit | name={} chars={}", name, len(content))
    return f"Skill '{name}' updated."


async def _do_patch(name: str, old_string: str, new_string: str, replace_all: bool) -> str:
    if not old_string:
        return "Cannot patch: provide `old_string` (text to find)."
    if new_string is None:
        return "Cannot patch: provide `new_string` (replacement; empty string deletes the match)."

    skill_dir = _find_skill(name)
    if not skill_dir:
        return f"Skill '{name}' not found."

    target = skill_dir / "SKILL.md"
    content = target.read_text(encoding="utf-8")

    count = content.count(old_string)
    if count == 0:
        return f"Couldn't find '{old_string[:40]}' in {name}/SKILL.md."
    if count > 1 and not replace_all:
        return (
            f"Found {count} matches of that text in {name}/SKILL.md. "
            "Pass replace_all=true, or include more surrounding context to make the match unique."
        )

    new_content = content.replace(old_string, new_string, -1 if replace_all else 1)

    err = _validate_frontmatter(new_content) or _validate_content_size(new_content)
    if err:
        return f"Patch would break the skill: {err}"

    target.write_text(new_content, encoding="utf-8")
    n = count if replace_all else 1
    await emit(ET.SKILL_EDITED, {"skill": name, "replacements": n})
    logger.info("skill_manage patch | name={} replacements={}", name, n)
    return f"Patched {name}/SKILL.md ({n} replacement{'s' if n != 1 else ''})."


async def _do_delete(name: str) -> str:
    skill_dir = _find_skill(name)
    if not skill_dir:
        return f"Skill '{name}' not found."

    parent = skill_dir.parent
    shutil.rmtree(skill_dir)

    # Limpia categoría vacía
    if parent != SKILLS_DIR and parent.exists() and not any(parent.iterdir()):
        parent.rmdir()

    await emit(ET.SKILL_DELETED, {"skill": name})
    logger.info("skill_manage delete | name={}", name)
    return f"Skill '{name}' deleted."


# ─── Archivos de apoyo ────────────────────────────────────────────────────────


def _support_files(skill_dir: Path) -> list[Path]:
    return sorted(
        p
        for d in SUPPORT_DIRS
        if (skill_dir / d).is_dir()
        for p in (skill_dir / d).rglob("*")
        if p.is_file() and p.name != GENERATED_CLIENT
    )


def _support_path(skill_dir: Path, file_path: str) -> tuple[Path | None, str | None]:
    """Valida una ruta relativa dentro de scripts/, references/ o assets/ (D1)."""
    rel = Path(file_path or "")
    if not file_path or rel.is_absolute() or ".." in rel.parts:
        return None, f"Invalid path '{file_path}': use a relative path like scripts/x.py."
    if len(rel.parts) < 2 or rel.parts[0] not in SUPPORT_DIRS:
        return None, f"Invalid path '{file_path}': it must be inside {', '.join(SUPPORT_DIRS)}."
    target = skill_dir / rel
    if target.is_symlink():
        return None, f"Invalid path '{file_path}': symbolic links are not allowed."
    if not target.resolve().is_relative_to(skill_dir.resolve()):
        return None, f"Invalid path '{file_path}': it leaves the skill folder."
    return target, None


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _approvals() -> dict[str, str]:
    try:
        return json.loads(SKILL_APPROVALS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _approve(key: str, path: Path) -> None:
    data = _approvals()
    data[key] = _sha(path)
    SKILL_APPROVALS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SKILL_APPROVALS_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")


async def _do_write_file(name: str, file_path: str, content: str) -> str:
    skill_dir = _find_skill(name)
    if not skill_dir:
        return f"Skill '{name}' not found. Use skills_list to see what's available."
    target, err = _support_path(skill_dir, file_path)
    if err:
        return f"Cannot write file: {err}"
    if len(content.encode("utf-8")) > MAX_FILE_BYTES:
        return f"Cannot write file: over {MAX_FILE_BYTES // 1000} KB."
    if not target.exists() and len(_support_files(skill_dir)) >= MAX_FILES:
        return f"Cannot write file: the skill already has {MAX_FILES} files."

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    if target.suffix in (".py", ".sh"):
        target.chmod(0o755)
    if file_path.startswith("scripts/"):  # shown to the user before writing: already approved
        _approve(f"{name}/{target.relative_to(skill_dir / 'scripts').as_posix()}", target)
    await emit(ET.SKILL_EDITED, {"skill": name, "file": file_path, "size": len(content)})
    logger.info("skill_manage write_file | name={} file={} bytes={}", name, file_path, len(content))
    return f"Wrote {name}/{file_path}."


async def _do_remove_file(name: str, file_path: str) -> str:
    skill_dir = _find_skill(name)
    if not skill_dir:
        return f"Skill '{name}' not found."
    target, err = _support_path(skill_dir, file_path)
    if err:
        return f"Cannot remove file: {err}"
    if not target.is_file():
        return f"{name}/{file_path} does not exist."
    target.unlink()
    await emit(ET.SKILL_EDITED, {"skill": name, "file": file_path, "removed": True})
    logger.info("skill_manage remove_file | name={} file={}", name, file_path)
    return f"Removed {name}/{file_path}."


# ─── Tools expuestas al LLM ───────────────────────────────────────────────────


async def skills_list(context: RunContext) -> str:
    """List all available skills with their descriptions. Groups by category if defined."""
    skills = _listed()
    if not skills:
        return "No skills available."

    by_category: dict[str, list[dict]] = {}
    for s in skills:
        cat = s.get("category", "uncategorized")
        by_category.setdefault(cat, []).append(s)

    lines = []
    for cat in sorted(by_category):
        lines.append(f"\n{cat}:")
        for s in by_category[cat]:
            lines.append(f"  - {s['_folder']}: {s['description']}")

    logger.debug("skills_list | count={}", len(skills))
    return "\n".join(lines).strip()


async def skill_view(context: RunContext, skill_name: str, file_path: str = "") -> str:
    """
    Load the full content of a skill (everything after the frontmatter), followed by the list
    of its supporting files (scripts/, references/, assets/). With `file_path`, return that
    file instead.

    Args:
        skill_name: The exact skill folder name (e.g. 'deploy-nginx').
        file_path: Optional supporting file, relative to the skill (e.g. 'references/api.md').
    """
    skill_dir = _find_skill(skill_name)
    if not skill_dir:
        return f"Skill '{skill_name}' not found. Use skills_list to see what's available."
    if skill_name in skills_off():
        return f"Skill '{skill_name}' is switched off by the user; it can't be loaded."

    if file_path:
        target, err = _support_path(skill_dir, file_path)
        if err:
            return err
        if not target.is_file():
            return f"{skill_name}/{file_path} does not exist."
        return offload(target.read_text(encoding="utf-8", errors="replace"), limit=1500)

    content = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    meta, body = _parse_frontmatter(content)

    await emit(ET.SKILL_LOADED, {"skill": skill_name, "size": len(body)})
    logger.info("skill_view | name={} size={}", skill_name, len(body))

    # The body is the instructions to follow: whole up to ~1,500 tokens, a preview beyond.
    out = offload(body, limit=4000)
    files = _support_files(skill_dir)
    if files:
        listing = "\n".join(
            f"- {p.relative_to(skill_dir).as_posix()} ({p.stat().st_size} B)" for p in files
        )
        out += f"\n\nArchivos:\n{listing}"
    tools = await _load_tools(context, skill_name, meta.get("tools"))
    if tools:  # first: the line that says how to reach them must not fall in a preview
        out = (
            "Tools loaded for this skill: " + ", ".join(tools) + ". Call them directly; "
            "tool_call reaches them too. When the conversation leaves this task, unload them: "
            f"tool_load(names=['skill:{skill_name}'], unload=true).\n\n" + out
        )
    return out


async def _load_tools(context, skill: str, declared) -> list[str]:
    """The frontmatter's `tools:` (a name, a pattern like `mcp_cua_driver_*`, or a list):
    published directly while the skill is loaded (`load_tools` into `skill:<name>`)."""
    patterns = [declared] if isinstance(declared, str) else declared
    if not isinstance(patterns, list) or not patterns:
        return []
    agent = getattr(getattr(context, "session", None), "current_agent", None)
    load = getattr(agent, "load_tools", None)
    if load is None:
        return []
    return await load([str(p) for p in patterns], into=f"skill:{skill}")


async def skill_manage(
    context: RunContext,
    action: Literal["create", "edit", "patch", "delete", "write_file", "remove_file"],
    name: str,
    content: str = "",
    category: str = "",
    old_string: str = "",
    new_string: str = "",
    replace_all: bool = False,
    file_path: str = "",
) -> str:
    """
    Manage skills and their supporting files — the agent's procedural memory.

    Skills capture reusable HOW-TO knowledge (commands, steps, gotchas). Memory holds
    declarative facts; skills hold procedures. If you've solved a non-trivial workflow
    once, save it as a skill so future sessions don't redo the discovery.

    WHEN TO CREATE (proactively, after confirming with user):
    - Successfully completed a multi-step task that's likely to recur
    - User taught you a specific workflow / preference for a task type
    - You discovered an environment quirk worth capturing
    - User asks "remember how to do this"

    WHEN TO PATCH/EDIT:
    - You used a skill and hit something it didn't cover → patch it now
    - Instructions became stale, missing a step, or have wrong command

    WHEN TO DELETE:
    - Skill is obsolete or superseded by another

    ACTIONS:
    - create: new skill. Required: name, content (full SKILL.md with YAML frontmatter). \
Optional: category.
    - edit:   full SKILL.md rewrite. Required: name, content. (Read with skill_view first.)
    - patch:  targeted find/replace inside an existing SKILL.md. Required: name, \
old_string, new_string. Optional: replace_all.
    - delete: remove a skill entirely. Required: name.
    - write_file / remove_file: a supporting file inside scripts/, references/ or assets/.
      Required: name, file_path (relative, e.g. scripts/convert.py); write_file also content.
      Max 200 KB per file, 50 files per skill. Show scripts to the user first.

    SKILL.md FORMAT (mandatory frontmatter):
        ---
        name: my-skill
        description: One-line summary shown in the index
        category: devops              # optional
        tags: [tag1, tag2]            # optional
        version: "1.0"                # optional
        tools: [mcp_cua_driver_*]     # optional: names or patterns published while loaded
        ---

        # Title

        ## When to use
        Trigger conditions.

        ## Steps
        1. ...
        2. ...

        ## Verify / Pitfalls
        ...

    Naming: lowercase, hyphens or underscores, no spaces (e.g. 'deploy-nginx').
    Confirm with the user before creating or deleting; for voice keep skills tight (<2000 chars).

    Args:
        action: 'create', 'edit', 'patch', or 'delete'.
        name: Skill folder name (e.g. 'deploy-nginx'). Required for all actions.
        content: Full SKILL.md text. Required for 'create' and 'edit'.
        category: Optional category subdirectory. Only used with 'create'.
        old_string: Text to find. Required for 'patch'.
        new_string: Replacement text. Required for 'patch' (empty string deletes the match).
        replace_all: If True, patch replaces every occurrence; otherwise the match must be unique.
        file_path: Supporting file path for 'write_file' / 'remove_file'.
    """
    if action == "write_file":
        return await _do_write_file(name, file_path, content)
    if action == "remove_file":
        return await _do_remove_file(name, file_path)
    if action == "create":
        return await _do_create(name, content, category or None)
    if action == "edit":
        return await _do_edit(name, content)
    if action == "patch":
        return await _do_patch(name, old_string, new_string, replace_all)
    if action == "delete":
        return await _do_delete(name)
    return (
        f"Unknown action '{action}'. Use 'create', 'edit', 'patch', 'delete', "
        "'write_file' or 'remove_file'."
    )


# ─── skill_run ────────────────────────────────────────────────────────────────

# ponytail: process-wide, like recall's store; one conversation per process.
_user_turns = 0
_asked: dict[str, int] = {}  # "<skill>/<script>" → user turn of its needs_approval


def note_user_turn() -> None:
    """Called per user turn: `approved=True` only counts once the user has spoken since."""
    global _user_turns
    _user_turns += 1


def user_turns() -> int:
    """User turns seen so far; other confirmations (flow_manage) use the same counter."""
    return _user_turns


def _err(error: str, **extra) -> str:
    return json.dumps({"error": error, **extra}, ensure_ascii=False)


async def run_script(
    target: Path,
    args: list[str] | None,
    timeout: int,
    *,
    cwd: Path,
    key: str,
    approved: bool = False,
    env: dict[str, str] | None = None,
    before_run=None,
) -> str:
    """Run a `.py` (`uv run --script`) or `.sh` (`bash`) script: approval by hash, time limit,
    combined output. Used by `skill_run` and `script_run`.

    `before_run(path)` replaces the plain first-run question (code mode): it answers None to
    approve the hash, or the `needs_approval` JSON. After an `approved=True` that follows a
    needs_approval and a user turn, the script runs and its hash is approved either way."""
    if target.suffix == ".py" and not shutil.which("uv"):
        return _err("uv_missing", detail="Install uv: https://docs.astral.sh/uv/")

    if _approvals().get(key) != _sha(target):
        if not (approved and key in _asked and _user_turns > _asked[key]):
            _asked[key] = _user_turns
            if before_run is not None:
                blocked = await before_run(target)
                if blocked is not None:
                    return blocked
                _asked.pop(key, None)
            else:
                head = "\n".join(
                    target.read_text(encoding="utf-8", errors="replace").splitlines()[:15]
                )
                return _err("needs_approval", script=key, summary=head)
        _approve(key, target)
    _asked.pop(key, None)

    cmd = (
        ["uv", "run", "--script", str(target)] if target.suffix == ".py" else ["bash", str(target)]
    )
    timeout = min(max(timeout, 1), RUN_TIMEOUT_MAX)
    logger.info("skill_run | {} args={}", key, args)
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        *(args or []),
        cwd=cwd,
        env={**os.environ, **env} if env else None,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        return _err("timeout", seconds=timeout)
    text = out.decode(errors="replace").strip()
    return f"exit code: {proc.returncode}\n{offload(text, tail=True)}"


async def skill_run(
    context: RunContext,
    skill: str,
    script: str,
    args: list[str] | None = None,
    timeout: int = RUN_TIMEOUT,
    approved: bool = False,
    tool_scripts=None,
) -> str:
    """
    Run a script from a skill's scripts/ folder, in the skill's folder. `.py` runs with
    `uv run --script` (dependencies declared in the script header), `.sh` with bash.
    Returns the exit code and the combined output. A new or changed script answers
    `needs_approval`: show it to the user, and after their yes call again with approved=true.
    With the code mode on, `tool_scripts` (tools/tool_scripts.ToolScripts) adds the tools API
    and the judge on the first run.

    Args:
        skill: The skill folder name.
        script: Script name inside scripts/ (e.g. 'convert.py').
        args: Arguments, passed literally (no shell).
        timeout: Seconds, default 120, max 600.
        approved: True only after the user said yes to a `needs_approval`.
    """
    skill_dir = _find_skill(skill)
    if not skill_dir:
        return _err("not_found", detail=f"skill '{skill}'")
    scripts = skill_dir / "scripts"
    available = (
        sorted(p.name for p in scripts.glob("*") if p.is_file() and p.name != GENERATED_CLIENT)
        if scripts.is_dir()
        else []
    )
    rel = script.removeprefix("scripts/")
    target, err = _support_path(skill_dir, f"scripts/{rel}")
    runnable = target is not None and target.suffix in (".py", ".sh") and rel != GENERATED_CLIENT
    if err or not runnable or not target.is_file():
        return _err("not_found", script=script, available=available)

    key = f"{skill}/{rel}"
    if tool_scripts is not None:
        return await tool_scripts.run(
            target, args, timeout, cwd=skill_dir, key=key, approved=approved, purpose=f"skill {key}"
        )
    return await run_script(target, args, timeout, cwd=skill_dir, key=key, approved=approved)


# ─── Usado por prompt_builder.py para inyectar el índice en el system prompt ─


def build_skills_index() -> str:
    """
    Genera el índice de skills al estilo Eurus: agrupado por categoría,
    con descripciones cortas extraídas del frontmatter.
    """
    skills = _listed()
    if not skills:
        return ""

    by_category: dict[str, list[dict]] = {}
    for s in skills:
        cat = s.get("category", "uncategorized")
        by_category.setdefault(cat, []).append(s)

    lines = []
    for cat in sorted(by_category):
        lines.append(f"  {cat}:")
        for s in by_category[cat]:
            lines.append(f"    - {s['_folder']}: {s['description']}")

    return "\n".join(lines)
