"""The code-agent operations Eurus used to ask the desktop for (`sendToAcp`, `listAcpSessions`…),
now answered by the core with the same result shapes. Shared by the `acp_*` tools, `AcpVoice`
and the flow engine. Contract: docs/acp.md.
"""

from __future__ import annotations

import re
import secrets
import time
from pathlib import Path

# Under the 20 s a tool call may take, so a late answer becomes a notice.
VOICE_WAIT = 15
# A session or agent that no longer exists is `state_gone`: Eurus releases its `code` context.
GONE = {"session_not_found", "Session not found"}


def reply(result: dict) -> dict:
    """`success`/`error` as before plus the standard `ok`/`code` (docs/client-contexts.md)."""
    failed = result.get("success") is False or ("success" not in result and "error" in result)
    if not failed:
        return {**result, "ok": True}
    error = result.get("error") if isinstance(result.get("error"), str) else ""
    code = (
        "state_gone"
        if error in GONE
        else error
        if re.fullmatch(r"[a-z_]+", error or "")
        else "failed"
    )
    return {**result, "ok": False, "code": code}


def _s(value) -> str | None:
    return str(value) if isinstance(value, str | int) and str(value) else None


async def call(core, method: str, payload: dict) -> dict:
    """One operation. Never raises: a missing core or a failed op is `{success: false}`."""
    try:
        return reply(await _call(core, method, payload or {}))
    except ConnectionError as exc:
        return reply({"success": False, "error": "core_unavailable", "detail": str(exc)})
    except RuntimeError as exc:
        return reply({"success": False, "error": str(exc)})


async def call_checked(core, method: str, payload: dict) -> dict:
    """`call`, but a wrong id while sessions are still open is `session_not_found` with the
    open ones, not `state_gone` (which would make Eurus drop sessions that are alive)."""
    result = await call(core, method, payload)
    if result.get("code") != "state_gone":
        return result
    open_ = (await call(core, "listAcpSessions", {})).get("sessions") or []
    if not open_:
        return result
    keep = ("session", "title", "cwd", "busy", "state", "hidden")
    return {
        **result,
        "code": "session_not_found",
        "openSessions": [{k: s.get(k) for k in keep} for s in open_],
    }


# The files of the user's last typed message, as references (path and name, never their
# content): what `acp_send` with `attachments` hands the agent. The worker sets it per typed turn.
# ponytail: one list per process (one call per worker); per participant if a call ever has two.
LAST_ATTACHMENTS: list[dict] = []


def remember_attachments(items: list[dict]) -> None:
    LAST_ATTACHMENTS[:] = [i for i in items if i.get("path")]


def _references(p: dict) -> list[dict]:
    """`resource_link` blocks for the user's attachments (`attachments`) and the paths Eurus
    names (`files`): the agent gets where each file is and reads it only if it needs it."""
    refs = list(LAST_ATTACHMENTS) if p.get("attachments") else []
    refs += [{"path": f} for f in p.get("files") or [] if isinstance(f, str) and f.strip()]
    blocks, seen = [], set()
    for r in refs:
        path = Path(r["path"]).expanduser().absolute()
        if path in seen:
            continue
        seen.add(path)
        blocks.append(
            {"type": "resource_link", "uri": path.as_uri(), "name": r.get("name") or path.name}
        )
    return blocks


async def work_sessions(core) -> list[dict]:
    """The open sessions to work with: a routine's is only to be watched, from its routine."""
    listed = (await core.call("list")).get("sessions") or []
    return [s for s in listed if s.get("kind") != "routine"]


async def open_session(core, **args) -> dict:
    """The one way Eurus opens a session: loose, of a task, for code or for a flow. The host
    resolves profile, folder and model; here its errors get a code and what it answers one
    shape. `modelError`: the model asked for is not there and the agent's own is in use."""
    try:
        r = await core.call("open", timeout=120, **_some(**args))
    except RuntimeError as exc:
        code, _, detail = str(exc).partition(": ")
        if detail and re.fullmatch(r"[a-z_]+", code):
            return {"success": False, "session": None, "error": code, "detail": detail}
        return {"success": False, "session": None, "error": str(exc)}
    models, current = models_in(r.get("init"))
    out = {
        "success": bool(r.get("session")),
        "session": r.get("session"),
        "turnId": r.get("turnId"),
        "cwd": r.get("cwd"),
        "isolated": bool(r.get("isolated")),
        "branch": r.get("branch"),
        "models": models,
        "model": current,
    }
    if r.get("modelError"):
        out["modelError"] = r["modelError"]
        out["warning"] = "model_unavailable: tell the user which model is in use instead."
        out["modelInUse"] = current
    return out


def models_in(options: dict | None) -> tuple[list[dict], str | None]:
    """`([{id, name}], the one in use)` of a session's `init` or `options`."""
    listed = (options or {}).get("models") or {}
    models = [
        {"id": m["modelId"], "name": m.get("name") or m["modelId"]}
        for m in listed.get("availableModels") or []
        if m.get("modelId")
    ]
    return models, listed.get("currentModelId")


async def _call(core, method: str, p: dict) -> dict:
    session = _s(p.get("session") or (p.get("sessionId") if method == "cancelAcp" else None))
    if method == "sendToAcp":
        message = p.get("message")
        if not message:
            return {"success": False, "error": "No message provided"}
        refs = _references(p)
        args = {
            "content": [{"type": "text", "text": str(message)}, *refs] if refs else str(message)
        }
        if session:
            args["id"] = session
        # Without one the core takes it as typed by the user (`direct-`): never announced.
        turn = f"turn-{int(time.time() * 1000)}-{secrets.token_hex(3)}"
        args["turnId"] = _s(p.get("turnId")) or turn
        if p.get("waitForResponse") and not p.get("attachments"):
            r = await core.call("prompt", wait=VOICE_WAIT, timeout=VOICE_WAIT + 10, **args)
            if r.get("error"):
                return {"success": False, "error": r["error"], "session": r.get("session")}
            out = {
                "success": True,
                "response": r.get("response"),
                "timeout": bool(r.get("timeout")),
            }
            if r.get("timeout"):
                out["turnId"] = r.get("turnId")
            return out
        r = await core.call("prompt", **args)
        if r.get("error"):
            return {"success": False, "error": r["error"], "session": r.get("session")}
        return {"success": True, "session": r.get("session"), "turnId": r.get("turnId")}
    if method == "listAcpSessions":
        return {"sessions": await work_sessions(core)}
    if method == "listAcpHistory":
        return await core.call("history", **_some(id=session, cwd=_s(p.get("cwd"))))
    if method == "readAcpLastTurns":
        args = _some(
            sessionId=_s(p.get("sessionId")), cwd=_s(p.get("cwd")), profile=_s(p.get("profile"))
        )
        if p.get("count") is not None:
            args["count"] = p["count"]
        return await core.call("last_turns", **args)
    if method == "loadAcpSession":
        if not _s(p.get("sessionId")):
            return {"success": False, "error": "session_not_found"}
        return await core.call(
            "load", timeout=120, **_some(sessionId=p["sessionId"], cwd=_s(p.get("cwd")))
        )
    if method == "getAcpOptions":
        return await core.call("options", **_some(id=session))
    if method == "setAcpOption":
        if not p.get("configId") or p.get("value") is None:
            return {"error": "configId and value are required"}
        return await core.call(
            "set_option", configId=str(p["configId"]), value=str(p["value"]), **_some(id=session)
        )
    if method == "createAcpSession":
        args = _some(
            cwd=_s(p.get("cwd")),
            message=_s(p.get("message")),
            profile=_s(p.get("profile")),
            model=_s(p.get("model")),
            mode=_s(p.get("mode")),
        )
        out = await open_session(core, isolate=p.get("isolate") is not False, **args)
        return {
            k: v
            for k, v in out.items()
            if k not in ("models", "model") and (v is not None or k in ("session", "turnId", "cwd"))
        }
    if method == "endAcp":
        if not session:
            return {"success": False, "error": "Missing session"}
        return {"success": True, **await core.call("end", id=session)}
    if method == "cancelAcp":
        if not session:
            return {"success": False, "error": "Missing sessionId"}
        return await core.call("cancel", id=session)
    if method == "restartAcpHost":
        return {"success": True, **await core.call("restart", force=bool(p.get("force")))}
    raise RuntimeError(f"unknown operation {method}")


def _some(**kw) -> dict:
    return {k: v for k, v in kw.items() if v is not None}


METHODS = frozenset(
    {
        "sendToAcp",
        "listAcpSessions",
        "listAcpHistory",
        "readAcpLastTurns",
        "loadAcpSession",
        "getAcpOptions",
        "setAcpOption",
        "createAcpSession",
        "cancelAcp",
    }
)
