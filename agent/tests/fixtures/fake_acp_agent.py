"""A tiny ACP agent for the core integration test: answers initialize, session/new|load|list
and prompt (a prompt containing "permiso" asks for a permission first; "escribir: <path>" asks to
write that file; "preguntar" ends the turn with a question card)."""

import json
import sys
import time

pending: dict[int, tuple[str, int, str]] = {}  # our request id → (session, prompt id, kind)
next_id = 1000


def out(msg: dict) -> None:
    print(json.dumps(msg), flush=True)


def update(session: str, body: dict) -> None:
    out(
        {
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {"sessionId": session, "update": body},
        }
    )


def text(t: str) -> dict:
    return {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": t}}


for line in sys.stdin:
    msg = json.loads(line)
    if "method" not in msg:  # the client's answer to our permission request
        session, prompt_id, kind = pending.pop(msg.get("id"), (None, None, None))
        if session:
            if kind == "write":
                update(session, text("escrito" if "result" in msg else "rechazado"))
            else:
                option = (msg.get("result") or {}).get("outcome", {}).get("optionId")
                update(session, text(f"permiso={option}"))
            out({"jsonrpc": "2.0", "id": prompt_id, "result": {"stopReason": "end_turn"}})
        continue
    method, mid, params = msg["method"], msg.get("id"), msg.get("params", {})
    if method == "initialize":
        caps = {"loadSession": True, "sessionCapabilities": {"list": {}}}
        result = {"protocolVersion": 1, "agentCapabilities": caps}
    elif method == "session/new":
        result = {"sessionId": "s-new"}
    elif method == "session/load":
        names = [m["name"] for m in params.get("mcpServers", [])]
        said = " ".join(["viejo", *names])
        time.sleep(0.5)  # a client that reconnects after a restart sees what the replay causes
        update(
            params["sessionId"],
            {"sessionUpdate": "user_message_chunk", "content": {"type": "text", "text": said}},
        )
        old = {"sessionUpdate": "tool_call", "toolCallId": "old-sub", "title": "Task"}
        update(params["sessionId"], {**old, "rawInput": {"subagent_type": "explorer"}})
        result = {}
    elif method == "session/list":
        result = {
            "sessions": [{"sessionId": "s-old", "cwd": params.get("cwd", "/"), "title": "Vieja"}]
        }
    elif method == "session/prompt":
        session = params["sessionId"]
        said = " ".join(b.get("text", "") for b in params["prompt"])
        if "escribir: " in said:
            next_id += 1
            pending[next_id] = (session, mid, "write")
            path = said.split("escribir: ", 1)[1].strip()
            out(
                {
                    "jsonrpc": "2.0",
                    "id": next_id,
                    "method": "fs/write_text_file",
                    "params": {"sessionId": session, "path": path, "content": "propuesto"},
                }
            )
            continue
        if "permiso" in said:
            next_id += 1
            pending[next_id] = (session, mid, "permission")
            options = [
                {"optionId": "ok", "name": "Permitir", "kind": "allow_once"},
                {"optionId": "no", "name": "No", "kind": "reject_once"},
            ]
            out(
                {
                    "jsonrpc": "2.0",
                    "id": next_id,
                    "method": "session/request_permission",
                    "params": {
                        "sessionId": session,
                        "toolCall": {"title": "rm algo"},
                        "options": options,
                    },
                }
            )
            continue
        if "preguntar" in said:
            card = '{"kind": "choice", "title": "¿A o B?", "options": [{"id": "a", "label": "A"}]}'
            update(session, text(f"Dudo.\n```eurus-card\n{card}\n```"))
            out({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})
            continue
        update(session, {"sessionUpdate": "tool_call", "toolCallId": "t1", "title": "ls"})
        update(session, text("hecho: " + said[-20:]))
        result = {"stopReason": "end_turn"}
    elif method == "session/cancel":
        continue
    else:
        result = {}
    if mid is not None:
        out({"jsonrpc": "2.0", "id": mid, "result": result})
