from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path

from eurus.code_agents.host import acp, store
from eurus.code_agents.host import sessions as S
from eurus.config.reasoning import EFFORTS, thinking_off

_login: dict[str, asyncio.subprocess.Process] = {}
_known: dict[str, list[dict]] = {}


def commands(profile: dict) -> tuple[str, list[str], list[str]] | None:
    base = [str(profile.get("command") or ""), *map(str, profile.get("args") or [])]
    if any("claude-agent-acp" in c for c in base):
        cli = [*base, "--cli", "auth"]
        return "claude", [*cli, "status"], [*cli, "login", "--claudeai"]
    if any("codex-acp" in c for c in base):
        return "chatgpt", [*base, "cli", "login", "status"], [*base, "cli", "login"]
    return None


async def _signed_in(kind: str, command: list[str]) -> bool:
    proc = await asyncio.create_subprocess_exec(
        *command,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), 20)
    except TimeoutError:
        proc.kill()
        return False
    if kind == "chatgpt":
        return proc.returncode == 0
    try:
        return json.loads(out).get("loggedIn") is True
    except (ValueError, AttributeError):
        return False


async def _models(kind: str, profile: dict) -> list[dict]:
    key = json.dumps([profile.get("command"), profile.get("args"), profile.get("env")])
    if key in _known:
        return _known[key]
    cwd = Path(store.home()) / ".eurus" / "llm"
    cwd.mkdir(parents=True, exist_ok=True)
    conn = None
    try:
        async with asyncio.timeout(28):
            conn = await acp.Conn.spawn(S.llm_profile(profile), str(cwd), acp.Inbound())
            client = {"protocolVersion": 1, "clientCapabilities": S.LLM_CLIENT}
            caps = acp.capabilities(await conn.request("initialize", client))
            params = S.session_params(True, {"cwd": str(cwd), "mcpServers": []}, caps)
            session = await conn.request("session/new", params)
            models = [
                m
                for m in (acp.extract_models(session) or {}).get("availableModels") or []
                if kind != "chatgpt" or m.get("description")
            ]
            option, out = acp.model_option_id(session), []
            for m in models:
                mid = m["modelId"]
                efforts = []
                if option:
                    choose = {"sessionId": session["sessionId"], "configId": option, "value": mid}
                    chosen = await conn.request("session/set_config_option", choose)
                    efforts = _efforts(chosen, mid)
                out.append({"id": mid, "name": m.get("name") or mid, "efforts": efforts})
    except (acp.AcpError, OSError, TimeoutError):
        return []
    finally:
        if conn is not None:
            conn.kill()
    if out:
        _known[key] = out
    return out


def _efforts(session: dict, model: str) -> list[str]:
    listed = {
        o.get("value")
        for c in session.get("configOptions") or []
        if c.get("id") in ("effort", "reasoning_effort")
        for o in c.get("options") or []
    }
    return [e for e in EFFORTS if e in listed or (e == "none" and thinking_off(model))]


async def auth(profile: dict, login: bool) -> dict:
    found = commands(profile)
    if found is None:
        return {"supported": False}
    kind, status, sign_in = found
    if shutil.which(status[0]) is None:
        return {"supported": True, "kind": kind, "installed": False, "signedIn": False}
    if login:
        if (old := _login.pop(kind, None)) and old.returncode is None:
            old.terminate()
        _login[kind] = await asyncio.create_subprocess_exec(
            *sign_in,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
    pending = (p := _login.get(kind)) is not None and p.returncode is None
    signed, models = False, []
    if not login:
        signed, models = await asyncio.gather(_signed_in(kind, status), _models(kind, profile))
    return {
        "supported": True,
        "kind": kind,
        "installed": True,
        "signedIn": signed,
        "pending": pending,
        "models": models if signed else [],
    }
