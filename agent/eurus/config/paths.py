"""Stable paths shared by hosts and adapters, independent of working directory."""

from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parents[1]
PROJECT_DIR = PACKAGE_DIR.parent
CONFIG_PATH = PACKAGE_DIR / "config/config.yaml"
MEMORY_DIR = PACKAGE_DIR / "memory"
SKILLS_DIR = PACKAGE_DIR / "skills"
# Default of `projects.dir`; the host resolves the configured one (docs/projects.md).
PROJECTS_DIR = PACKAGE_DIR / "memory/projects"
ACTIVE_PROJECT_PATH = PROJECT_DIR / "storage/active_project"
FLOWS_DIR = PACKAGE_DIR / "flows"
SKILL_APPROVALS_PATH = PACKAGE_DIR / "storage/skill_approvals.json"
# Voice brain over ACP: its agent session and the last chat item it was sent.
ACP_LLM_PATH = PACKAGE_DIR / "storage/acp_llm.json"
ACP_SKILLS_DIR = PACKAGE_DIR / "storage/acp_skills"
TOOL_SCRIPTS_DIR = PACKAGE_DIR / "storage/tool_scripts"
# Voice switches (`settings` tool), applied over config.yaml at startup.
SETTINGS_OVERLAY_PATH = PROJECT_DIR / "storage/settings.json"
# Tools the user switched off in the client (`toolSet` RPC): a JSON list of names.
TOOLS_OFF_PATH = PROJECT_DIR / "storage/tools_off.json"
# Groups the user makes of the tools in the client (`toolGroups` RPC), and every change to them.
TOOL_GROUPS_PATH = PROJECT_DIR / "storage/tool_groups.json"
TOOL_GROUPS_LOG_PATH = PROJECT_DIR / "storage/tool_groups.jsonl"
# Skills switched off in the client (`skillSet` RPC): a JSON list of folder names.
SKILLS_OFF_PATH = PROJECT_DIR / "storage/skills_off.json"
TRACES_DIR = PACKAGE_DIR / "storage/traces"
ROUTINES_PATH = PROJECT_DIR / "storage/routines.json"
REVIEWS_PATH = PROJECT_DIR / "storage/reviews.json"
FLOW_RUNS_DIR = PACKAGE_DIR / "storage/flow_runs"
MEMORY_INDEX_PATH = PROJECT_DIR / "storage/memory.db"
NOTES_INDEX_PATH = PROJECT_DIR / "storage/notes.db"
NOTE_ALIASES_PATH = PROJECT_DIR / "storage/note_aliases.jsonl"
CONSOLE_LOG_PATH = PACKAGE_DIR / "storage/logs/console_v2.log"


def project_path(value: str | Path) -> Path:
    path = Path(value).expanduser()
    return (path if path.is_absolute() else PROJECT_DIR / path).resolve()


def package_path(value: str | Path) -> Path:
    """Logging historically resolves relative to the package, unlike model caches."""
    path = Path(value).expanduser()
    return (path if path.is_absolute() else PACKAGE_DIR / path).resolve()
