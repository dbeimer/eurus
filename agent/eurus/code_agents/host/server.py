"""The ACP host's Unix socket: one JSON line per message, requests `{req, op, …}` answered with
`{req, …}` or `{req, error}`, and events `{ev, …}`. Contract: docs/acp.md."""

from __future__ import annotations

import asyncio
import glob
import json
import os
import subprocess
import sys

from eurus.application import questions as cards
from eurus.code_agents.host import questions as Q
from eurus.code_agents.host import sessions as S
from eurus.code_agents.host.acp import LINE_LIMIT
from eurus.code_agents.host.auth import auth
from eurus.code_agents.host.core import CORE, Client, HostError, dir, socket_path
from eurus.code_agents.host.sessions import text

OPENER = "open"
_tasks: set[asyncio.Task] = set()


async def serve_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    c = CORE
    c.next_client += 1
    cid = c.next_client
    c.clients[cid] = Client(writer)
    try:
        while line := await reader.readline():
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if isinstance(msg, dict):
                task = asyncio.create_task(_answer(cid, msg))
                _tasks.add(task)
                task.add_done_callback(_tasks.discard)
    except (ValueError, ConnectionError):
        pass
    finally:
        writer.close()
        c.clients.pop(cid, None)
        c.voices = [v for v in c.voices if v != cid]
        for s in list(c.sessions.values()):
            watched = len(s.viewers)
            s.viewers = {v for v in s.viewers if v[0] != cid}
            if len(s.viewers) < watched:
                S.close_unwatched(s.id)
        # Notices it never acknowledged go to the next voice client.
        for n in c.notices:
            if n[1] == cid:
                n[1] = None
        c.flush_notices()


async def _answer(cid: int, msg: dict) -> None:
    try:
        out = await handle(cid, str(msg.get("op") or ""), msg)
        if not isinstance(out, dict):
            out = {"result": out}
    except Exception as exc:
        out = {"error": str(exc) or type(exc).__name__}
    out["req"] = msg.get("req")
    if client := CORE.clients.get(cid):
        client.send(json.dumps(out))


def _requests(cid: int) -> list[dict]:
    """Pending permissions and writes, plus the open questions for who can show them."""
    client = CORE.clients.get(cid)
    asked = Q.open_questions() if client and client.questions else []
    return [p.request for p in CORE.pending.values()] + asked


def _required(m: dict, key: str) -> str:
    if (v := text(m.get(key))) is None:
        raise HostError(f"{key} required")
    return v


async def handle(cid: int, op: str, m: dict):
    c = CORE
    if op == "hello":
        if (client := c.clients.get(cid)) and m.get("questions") is True:
            client.questions = True
        if m.get("role") == "voice":
            if client := c.clients.get(cid):
                client.voice = True
            c.voices = [v for v in c.voices if v != cid] + [cid]
            c.flush_notices()
        if isinstance(m.get("eurusMcp"), dict):
            c.announce_mcp(m["eurusMcp"])
        return {"ok": True, "pid": os.getpid(), "host": "python"}
    if op == "ack":
        c.notices = [n for n in c.notices if n[0].get("key") != m.get("notice")]
        return {"ok": True}
    if op == "list":
        return {"sessions": S.list_sessions()}
    if op == "requests":
        return {"requests": _requests(cid)}
    if op == "active":
        sid = text(m.get("id"))
        c.active = sid if sid in c.sessions else None
        return {"ok": True}
    if op == "open":
        out = await S.open_session(S.OpenOpts.from_msg(m))
        s = c.sessions.get(out["session"])
        if s and s.kind == "routine" and not out["existed"]:
            # Whoever opens it counts as watching until someone attaches: it never stays alone.
            if cid in c.clients:
                s.viewers.add((cid, OPENER))
            S.close_unwatched(s.id)
        return out
    if op == "attach":
        sid, sub = _required(m, "id"), text(m.get("sub")) or "main"
        s = c.sessions.get(sid)
        if s is None:
            raise HostError("Session not found")
        s.viewers = {v for v in s.viewers if v[1] != OPENER} | {(cid, sub)}
        return {
            "session": sid, "init": s.init_state(), "busy": s.busy or s.external,
            "replay": s.replay.items,
            "replayTrimmed": s.replay.trimmed, "commands": s.commands, "title": s.title,
            "requests": [r for r in _requests(cid) if r.get("session") == sid],
        }  # fmt: skip
    if op == "detach":
        sid, sub = text(m.get("id")) or "", text(m.get("sub")) or "main"
        if s := c.sessions.get(sid):
            s.viewers.discard((cid, sub))
            S.close_unwatched(sid)
        return {"ok": True}
    if op == "prompt":
        sub = text(m.get("sub"))
        w = m.get("wait")
        wait = (
            max(1, min(600, w))
            if isinstance(w, int) and not isinstance(w, bool) and w >= 0
            else None
        )
        return await S.prompt(
            text(m.get("id")), m.get("content"), text(m.get("turnId")),
            (cid, sub) if sub else None, wait,
        )  # fmt: skip
    if op == "cancel":
        return S.cancel(text(m.get("id")) or "")
    if op == "respond":
        rid = _required(m, "request")
        if rid.startswith("q-"):
            return await Q.respond(rid, m, S.prompt)
        return {"ok": S.respond(rid, m)}
    if op == "card":  # operations on an open form
        return Q.change(_required(m, "request"), m)
    if op == "dismiss":
        return await Q.dismiss(_required(m, "request"), _required(m, "message"), S.prompt)
    if op == "question":
        if m.get("id") is None and isinstance(m.get("card"), dict):
            return {"question": Q.ask_own(cards.card(m["card"]))}
        s = c.sessions.get(_required(m, "id"))
        if s is None:
            raise HostError("Session not found")
        if not isinstance(m.get("card"), dict):
            raise HostError("card required")
        return {"question": Q.ask(s, cards.card(m["card"]), text(m.get("turnId")) or "")}
    if op == "to_code":
        return await S.to_code(
            _required(m, "id"), _required(m, "message"), text(m.get("turnId")),
            text(m.get("model")), text(m.get("cwd")), text(m.get("request")),
        )  # fmt: skip
    if op == "options":
        return S.options(text(m.get("id")))
    if op == "auth":
        return await auth(S.resolve_profile(_required(m, "profile")), m.get("login") is True)
    if op == "set_option":
        return await S.set_option(text(m.get("id")), _required(m, "configId"), m.get("value"))
    if op == "mcp":
        return S.mcp_state(_required(m, "id"))
    if op == "set_mcp":
        return await S.set_mcp(_required(m, "id"), _required(m, "name"), m.get("on") is True)
    if op == "restart":
        return S.restart(bool(m.get("force")))
    if op == "agent_sessions":
        found = await S.agent_sessions(text(m.get("id")) or "", text(m.get("cwd")))
        return {"sessions": found}
    if op == "history":
        return await S.history(text(m.get("id")), text(m.get("cwd")))
    if op == "last_turns":
        return await S.last_turns(m)
    if op == "load":
        if sid := text(m.get("id")):
            try:
                return await S.load_into(sid, text(m.get("sessionId")) or "")
            except S.LoadError as exc:
                return {"success": False, "error": exc.code, "detail": exc.detail}
        return await S.load(
            text(m.get("sessionId")) or "", text(m.get("cwd")), text(m.get("profile")),
            text(m.get("model")),
        )  # fmt: skip
    if op == "reset":
        return await S.reset(_required(m, "id"))
    if op == "hide":
        # Closing the panel only hides the session: it keeps running and listed.
        s = c.sessions.get(_required(m, "id"))
        if s is None:
            raise HostError("Session not found")
        s.hidden = m.get("hidden") is not False
        c.changed()
        return {"ok": True}
    if op == "end":
        CORE.restoring.pop(_required(m, "id"), None)  # closed on purpose: not for the next start
        S.end(_required(m, "id"))
        return {"ok": True}
    raise HostError(f"unknown op: {op}")


async def run() -> None:
    """Serves until killed. Returns at once if another ACP host already answers."""
    path = socket_path()
    dir().mkdir(parents=True, exist_ok=True)
    try:
        _, w = await asyncio.open_unix_connection(str(path))
        w.close()
        print(f"[acp-host] already running at {path}", file=sys.stderr, flush=True)
        return
    except OSError:
        pass
    path.unlink(missing_ok=True)
    server = await asyncio.start_unix_server(serve_client, str(path), limit=LINE_LIMIT)
    os.chmod(path, 0o600)
    print(f"[acp-host] listening at {path}", file=sys.stderr, flush=True)
    restore = asyncio.create_task(S.restore())
    _tasks.add(restore)
    watch = asyncio.create_task(S.watch_others())
    _tasks.add(watch)
    async with server:
        await server.serve_forever()


def adopt_shell_path() -> None:
    """A parent's PATH can look complete (Homebrew) and still miss nvm: take the login shell's
    PATH, keeping the inherited entries it lacks, so the agents (`claude-agent-acp`, `npx`) and
    the user's MCP servers are found."""
    mark = "__EURUS_PATH__"
    current = os.environ.get("PATH", "")
    try:
        out = subprocess.run(
            [os.environ.get("SHELL", "/bin/zsh"), "-ilc", f"printf '{mark}%s{mark}' \"$PATH\""],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10,
        ).stdout  # fmt: skip
        parts = out.split(mark)
        shell, why = (parts[1].strip() if len(parts) > 2 else ""), "no PATH in its output"
    except (OSError, subprocess.SubprocessError) as exc:
        shell, why = "", repr(exc)
    if "/" in shell:
        dirs = shell.split(":")
        dirs += [d for d in current.split(":") if d and d not in dirs]
    else:
        # Shell failed or was too slow: at least the usual install dirs.
        h = os.environ.get("HOME", "")
        S.log(f"login shell PATH failed ({why}): using the usual install dirs")
        # ponytail: every installed node, by name (v9 before v22); nvm's default if it matters.
        nvm = sorted(glob.glob(f"{h}/.nvm/versions/node/*/bin"), reverse=True)
        dirs = ["/opt/homebrew/bin", "/opt/homebrew/sbin", "/usr/local/bin", f"{h}/.local/bin",
                f"{h}/.cargo/bin", f"{h}/.orbstack/bin", *nvm, current]  # fmt: skip
    os.environ["PATH"] = ":".join(dirs)


def main() -> None:
    if os.environ.get("EURUS_ACP_SHELL_PATH", "1") != "0":
        adopt_shell_path()
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
