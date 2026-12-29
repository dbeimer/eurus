"""Text that other people wrote (docs/outside-content.md): which tools bring it, how the model
sees it, and how much harm a call could do if that text were behind it."""

from __future__ import annotations

import json
import re
import secrets
from collections.abc import Mapping

from eurus.application.approvals import writes_files
from eurus.application.commands import RESERVED_COMMAND, trusted

LOOK, CHANGE, DANGER = 0, 1, 2

BRINGS = frozenset(
    "web_search look_at_screen pdf_comments client_editor_get_context terminal_read "
    "acp_read_last_turns script_run skill_run".split()
)
_FETCHES = re.compile(
    r"\b(curl|wget|gh|playwright-cli|ssh|lynx|w3m)\b|https?://|\bgit\s+clone\b"
    r"|/Downloads/|\.eurus/browser"
)
_MARK = secrets.token_hex(4)

LOOKING_COMMANDS = [
    r"^(ls|cat|head|tail|wc|e?grep|fgrep|pwd|cd|echo|printf|date|whoami|which|file|stat|du|df"
    r"|cut|tr|nl|column|jq|diff|cmp|basename|dirname|realpath|readlink|ps|uname|sw_vers|sleep"
    r"|mdfind|mdls|lsof|type|test|uniq( -\w+)*$)(?!\S)",
    r"^find\b(?!.* -(exec|ok|delete|fprint|fls))",
    r"^rg\b(?!.* --pre)",
    r"^(sort|tree)\b(?!.* (-\w*o|--output|--compress))",
    r"^sed -n [\d,$]+p\b",
    r"^git( -C \S+)? (status|log|diff|show|blame|ls-files|rev-parse|describe)\b"
    r"(?!.* --(output|ext-diff))",
    r"^git( -C \S+)? (branch|remote|tag|worktree list|stash list)( -[arv]+)?$",
    r"^gh (pr|issue|run|repo|release|workflow) (view|list|status|diff|checks)\b",
    r"^gh (search \w+ |api [^-\s]\S*$)",
    r"^playwright-cli (open|goto|tab-new|tab-list|tab-select|find|snapshot|screenshot|go-back"
    r"|go-forward|reload|hover|mousewheel|close)\b",
]
CLICKS = r"^playwright-cli (click|dblclick|fill|press|type|select|check)\b"
EVERYDAY_COMMANDS = [
    CLICKS,
    r"^(mkdir|touch|cp|mv|open)\b",
    r"^git( -C \S+)? (add|commit|fetch|pull|merge)\b(?!.*(::| --upload-pack))",
    r"^pnpm (install$|dev\b|tauri\b|lint\b)",
]
_SENSITIVE_PATH = re.compile(
    r"\.(ssh|gnupg|aws|netrc|npmrc|pypirc|kube|docker)\b|\.env\b(?!\.example)|keychains?/"
    r"|\bid_(rsa|ed25519)|/credentials|acp-settings|\.eurus/(?!worktrees|browser)"
    r"|\.(z|ba)sh(rc|env|_profile)|\.z?profile\b|LaunchAgents|LaunchDaemons|Library/Cookies",
    re.I,
)
_KEY_VARIABLE = re.compile(r"\$\{?\w*(KEY|TOKEN|SECRET|PASSWORD)", re.I)

_RISK = {
    "script_run": CHANGE,
    "skill_run": CHANGE,
    "skill_manage": CHANGE,
    "skill_build": CHANGE,
    "acp_send": CHANGE,
    "code_start": CHANGE,
    "flow_run": CHANGE,
    "flow_manage": CHANGE,
    "permission_choose": CHANGE,
    "client_content_save_as": CHANGE,
    "client_mcp_add": DANGER,
}
_RISK_UNLESS = {
    "memory": ("action", (), CHANGE),
    "project": ("action", ("list", "activate", "deactivate"), CHANGE),
    "settings": ("action", ("list", "get"), CHANGE),
    "flow": ("action", ("list", "status"), CHANGE),
    "terminal_manage": ("action", ("list",), CHANGE),
    "client_mcp": ("action", ("list",), DANGER),
    "acp_set_option": ("configId", ("model", "effort", "agent"), DANGER),
}
_TERMINAL = ("terminal", "terminal_open")
_WATCHED = {*_RISK, *_RISK_UNLESS, *_TERMINAL, "acp_create_session", "task", "question_answer"}


def brings(name: str, args: Mapping) -> bool:
    """The result of this call may hold text somebody else wrote."""
    if name in _TERMINAL:
        return bool(_FETCHES.search(str(args.get("command") or "")))
    if name == "acp_send":
        return bool(args.get("waitForResponse"))
    return name in BRINGS or name.startswith("mcp_")


def mark(text: str, source: str) -> str:
    """`text` as data for the model; it cannot know the id that closes its own mark."""
    tag = "outside_content"
    return f'<{tag} from="{source}" id="{_MARK}">\n{text}\n</{tag} id="{_MARK}">'


def command_risk(command: str, everyday: list[str] = ()) -> int:
    """What is not known to look, or to be everyday work, is a danger."""
    if not command.strip():
        return LOOK
    if any(rx.search(command) for rx in (_SENSITIVE_PATH, _KEY_VARIABLE, RESERVED_COMMAND)):
        return DANGER
    if trusted(command, LOOKING_COMMANDS):
        return LOOK
    known = [*LOOKING_COMMANDS, *EVERYDAY_COMMANDS, *everyday]
    return CHANGE if trusted(command, known) else DANGER


def may_harm(name: str) -> bool:
    return name in _WATCHED or name.startswith("mcp_")


def risk(name: str, args: Mapping, everyday: list[str] = ()) -> int:
    """How much this call could do. An MCP tool that acts in the user's name always asks
    (`approvals.py`), so only the ones that touch files count here."""
    if name in _TERMINAL:
        return command_risk(str(args.get("command") or ""), everyday)
    if name.startswith("mcp_"):
        if _SENSITIVE_PATH.search(json.dumps(args, ensure_ascii=False)):
            return DANGER
        return CHANGE if writes_files(name) else LOOK
    if name == "acp_create_session":
        loose = args.get("mode") not in (None, "", "default", "plan")
        return DANGER if loose else CHANGE if args.get("message") else LOOK
    if name == "task":
        return CHANGE if args.get("action") == "start" else LOOK
    if name == "question_answer":
        return CHANGE if args.get("option") or args.get("text") else LOOK
    if name in _RISK_UNLESS:
        key, looks, level = _RISK_UNLESS[name]
        return LOOK if args.get(key) in looks else level
    return _RISK.get(name, LOOK)


def native(tool: str, kind: str, args: Mapping) -> tuple[str, dict]:
    """A call an ACP agent makes with its own tools, as the Eurus tool it amounts to."""
    command = args.get("command") or args.get("cmd")
    if command:
        return "terminal", {"command": " ".join(command) if isinstance(command, list) else command}
    if kind == "fetch" or tool in ("WebSearch", "WebFetch"):
        return "web_search", {}
    if kind in ("edit", "delete", "move") or tool in ("Write", "Edit"):
        return "mcp_agent_write_file", dict(args)
    return "mcp_agent_read_file" if kind == "read" or tool == "Read" else tool, dict(args)


def site(command: str) -> str | None:
    """The site a browser command opens."""
    found = re.findall(r"playwright-cli (?:open|goto|tab-new) .*?https?://([^/\s\"']+)", command)
    return found[-1].lower() if found else None


def clicks(command: str) -> bool:
    return trusted(command, [CLICKS])
