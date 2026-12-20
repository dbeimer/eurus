"""What the ACP host reads from disk: the desktop's settings (`acp-settings.json`: profiles, MCP
servers, worktree registry), git for the per-session worktrees, and Claude Code's transcripts.

The settings document belongs to the desktop app too: writes touch only `worktrees` and keep
every other key as it was.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from datetime import UTC, datetime
from pathlib import Path


def home() -> str:
    return os.environ.get("HOME", "")


def store_path() -> Path:
    h = Path(home())
    if sys.platform == "darwin":
        base = h / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or h / ".config")
    return base / "eurus" / "acp-settings.json"


def default_profile() -> dict:
    return {"id": "default", "name": "opencode", "command": "opencode", "args": ["acp"], "env": {}}


def _raw() -> dict:
    try:
        data = json.loads(store_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def read() -> dict:
    out = {"profiles": [default_profile()], "activeProfileId": "default", "worktrees": []}
    out.update(_raw())
    if not isinstance(out.get("mcpServers"), dict):
        out["mcpServers"] = {}
    return out


def active_profile() -> dict:
    s = read()
    profiles = s["profiles"] if isinstance(s["profiles"], list) else []
    found = next((p for p in profiles if p.get("id") == s.get("activeProfileId")), None)
    return found or default_profile()


# ── Worktree registry ───────────────────────────────────────────────────────


def worktrees() -> list[dict]:
    w = read().get("worktrees")
    return [e for e in w if isinstance(e, dict)] if isinstance(w, list) else []


def _save_worktrees(entries: list[dict]) -> None:
    data = _raw()
    data["worktrees"] = entries
    path = store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def add_worktree(entry: dict) -> None:
    _save_worktrees([e for e in worktrees() if e.get("path") != entry.get("path")] + [entry])


def update_worktree(path: str, patch: dict) -> None:
    _save_worktrees([{**e, **patch} if e.get("path") == path else e for e in worktrees()])


def remove_worktree(path: str) -> None:
    _save_worktrees([e for e in worktrees() if e.get("path") != path])


def worktree_by_path(p: str | None) -> dict | None:
    """`p` may be the worktree itself or a subfolder of it."""
    if not p:
        return None
    for e in worktrees():
        wt = e.get("path") or ""
        if wt and (p == wt or p.startswith(wt + "/")):
            return e
    return None


# ── git ─────────────────────────────────────────────────────────────────────


class GitError(Exception):
    pass


async def run_git(cwd: str, *args: str) -> str:
    """`git <args>` in `cwd`; stdout on success; no optional locks (reads never fight a commit)."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "git", "-c", "diff.autoRefreshIndex=false", *args,
            cwd=cwd or None,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )  # fmt: skip
    except OSError as exc:
        raise GitError(str(exc)) from None
    out, err = await proc.communicate()
    if proc.returncode:
        raise GitError(
            f"git {' '.join(args)} exited {proc.returncode}: {err.decode(errors='replace').strip()}"
        )
    return out.decode(errors="replace")


async def _ok(cwd: str, *args: str) -> bool:
    try:
        await run_git(cwd, *args)
        return True
    except GitError:
        return False


async def repo_root(cwd: str) -> str | None:
    try:
        return (await run_git(cwd, "rev-parse", "--show-toplevel")).strip() or None
    except (GitError, OSError):
        return None


async def head_commit(repo: str) -> str:
    return (await run_git(repo, "rev-parse", "HEAD")).strip()


async def add_worktree_git(repo: str, wt: str, branch: str, base: str | None) -> None:
    """With `base`: new branch from that commit. Without: check out an existing branch."""
    Path(wt).parent.mkdir(parents=True, exist_ok=True)
    if base:
        await run_git(repo, "worktree", "add", "-b", branch, wt, base)
    else:
        await run_git(repo, "worktree", "add", wt, branch)


async def is_clean(wt: str) -> bool:
    return not (await run_git(wt, "status", "--porcelain")).strip()


async def commits_ahead(repo: str, base: str, branch: str) -> int:
    out = (await run_git(repo, "rev-list", "--count", f"{base}..{branch}")).strip()
    return int(out) if out.isdigit() else 0


async def commit_exists(repo: str, commit: str) -> bool:
    return await _ok(repo, "cat-file", "-e", f"{commit}^{{commit}}")


async def branch_exists(repo: str, branch: str) -> bool:
    return await _ok(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}")


async def remove_worktree_git(repo: str, wt: str) -> None:
    await run_git(repo, "worktree", "remove", wt)  # never --force: git keeps a dirty worktree


async def delete_branch(repo: str, branch: str) -> None:
    await run_git(repo, "branch", "-d", branch)


async def prune_worktrees(repo: str) -> None:
    await run_git(repo, "worktree", "prune")


# ── Claude Code transcripts ─────────────────────────────────────────────────

RESPONSE_CAP = 20000  # beyond this it is a dump, not a reply
TITLE_CAP = 80


def claude_root() -> Path:
    return Path(home()) / ".claude" / "projects"


def project_dir(cwd: str, root: Path) -> Path:
    """Claude Code names a project folder after its cwd with "/" and "." turned into "-"."""
    return root / cwd.replace("/", "-").replace(".", "-")


def has_reader(profile: dict | None) -> bool:
    # ponytail: matched by name/command; add a profile field if more agents get readers.
    if not profile:
        return False
    words = [str(profile.get("name") or ""), str(profile.get("command") or "")]
    words += [str(a) for a in profile.get("args") or [] if isinstance(a, str)]
    return "claude" in " ".join(words).lower()


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(b.get("text") or "")
            for b in content
            if isinstance(b, dict) and b.get("type") == "text"
        )
    return ""


def read_last_turns(file: Path, count: int) -> dict:
    """The last `count` replies with text, newest first, plus the title. A reply is every
    assistant line between two user prompts."""
    # ponytail: reads the whole file; seek from the end if sessions get too big.
    turns: list[list] = []  # [parts, timestamp]
    in_turn = False
    ai_title = first_prompt = None
    for raw in file.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            line = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(line, dict) or line.get("isSidechain") is True:
            continue
        kind = line.get("type")
        message = line.get("message") if isinstance(line.get("message"), dict) else {}
        if kind == "ai-title":
            if isinstance(line.get("aiTitle"), str) and line["aiTitle"]:
                ai_title = line["aiTitle"]
        elif kind == "user":
            prompt = _text_of(message.get("content")).strip()
            if not prompt:
                continue  # tool_result only: same turn
            first_prompt = first_prompt or prompt
            in_turn = False
        elif kind == "assistant":
            text = _text_of(message.get("content")).strip()
            if not in_turn:
                turns.append([[], None])
                in_turn = True
            if text:
                turns[-1][0].append(text)
            if line.get("timestamp") is not None:
                turns[-1][1] = line["timestamp"]
    with_text = [t for t in turns if t[0]]
    replies = [
        {"text": "\n".join(parts)[:RESPONSE_CAP], "at": at}
        for parts, at in reversed(with_text[-count:] if count else [])
    ]
    title = ai_title or re.sub(r"\s+", " ", first_prompt or "")[:TITLE_CAP]
    updated = datetime.fromtimestamp(file.stat().st_mtime, UTC)
    return {
        "title": title,
        "turns": replies,
        "updatedAt": updated.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
    }


def find_transcript(session_id: str | None, dirs: list[str], root: Path) -> Path | None:
    """`dirs` are the project cwds to look in (repo + its worktrees). With a session id: that
    file (any project when no dirs). Without: the newest `.jsonl`."""
    if dirs:
        folders = [project_dir(d, root) for d in dirs]
    else:
        folders = [p for p in root.iterdir()] if root.is_dir() else []
    files = []
    for folder in folders:
        if not folder.is_dir():
            continue
        for f in folder.iterdir():
            if f.suffix == ".jsonl" and (session_id is None or f.name == f"{session_id}.jsonl"):
                files.append(f)
    files.sort(key=lambda f: f.stat().st_mtime, reverse=True)
    return files[0] if files else None


def transcript_updates(lines: list[str]) -> tuple[list[dict], bool]:
    """New transcript lines written by another client, as ACP updates for the viewers, and
    whether its turn ended in them."""
    out: list[dict] = []
    ended = False
    for raw in lines:
        try:
            line = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(line, dict) or line.get("isSidechain") is True:
            continue
        kind = line.get("type")
        message = line.get("message") if isinstance(line.get("message"), dict) else {}
        content = message.get("content")
        if isinstance(content, str):
            content = [{"type": "text", "text": content}]
        blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
        if kind == "system" and line.get("subtype") == "turn_duration":
            ended = True
        elif kind == "user" and line.get("isMeta") is not True:
            for b in blocks:
                if b.get("type") == "text" and b.get("text"):
                    out.append({"sessionUpdate": "user_message_chunk",
                                "content": {"type": "text", "text": b["text"]}})  # fmt: skip
                elif b.get("type") == "tool_result":
                    status = "failed" if b.get("is_error") else "completed"
                    out.append({"sessionUpdate": "tool_call_update",
                                "toolCallId": b.get("tool_use_id"), "status": status})  # fmt: skip
        elif kind == "assistant":
            for b in blocks:
                t = b.get("type")
                if t == "text" and b.get("text"):
                    out.append({"sessionUpdate": "agent_message_chunk",
                                "content": {"type": "text", "text": b["text"]}})  # fmt: skip
                elif t == "thinking" and b.get("thinking"):
                    out.append({"sessionUpdate": "agent_thought_chunk",
                                "content": {"type": "text", "text": b["thinking"]}})  # fmt: skip
                elif t == "tool_use":
                    out.append({"sessionUpdate": "tool_call", "toolCallId": b.get("id"),
                                "title": b.get("name") or "tool", "kind": "other",
                                "status": "in_progress", "rawInput": b.get("input")})  # fmt: skip
            if message.get("stop_reason") == "end_turn":
                ended = True
    return out, ended
