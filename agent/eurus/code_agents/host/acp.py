"""Code agents over ACP: JSON-RPC 2.0, one JSON line per message on the agent's stdio.

Messages stay untyped dicts on purpose: the panels render the protocol's own JSON, so fields
from agents newer than this code reach them instead of being dropped.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
import sys
from pathlib import Path

# Eurus' instructions, sent once per session: as `systemPrompt` when the agent supports it,
# otherwise prepended to the session's first prompt.
EURUS_INSTRUCTIONS = """<system-reminder>
Eurus runtime rules (apply to your replies, do not echo):
• Every file you mention MUST be a markdown link whose URL is the full path: [filename.ext](full/relative/or/absolute/path/filename.ext). Never write a bare filename — always include its directory.
• If the path has spaces, the URL MUST be wrapped in angle brackets so CommonMark parses it correctly: [My File.pdf](</Users/x/My File.pdf>). Do NOT URL-encode (no %20). Do NOT escape with backslash. Use angle brackets.
• Folders: plain text only, no code, no link.
• While working, do not narrate the process unless the user asks. When you finish a task, a short summary of what you did is fine. No long explanations unless asked. If the user must decide something, ask one short question.
• When you finish, say in one sentence if anything is left unverified (e.g. not tried in the real app).
• If the user waits for a command's result (a wait, a count, tests, a build), run it in the foreground and end the turn when it finished, with the result: the end of your turn is what notifies the user. Background only for processes meant to keep running (servers, watchers).

Messages that start with [Eurus voice] are spoken by the user, who hears your answer instead of reading it. Each one brings its own voice rules: they win over every other rule on length or format, here and in the user's files.

Questions (this overrides "ask one short question"): when you need a confirmation, a choice or a piece of data you cannot settle yourself, ask it as the last thing of your turn and END the turn. Do none of the work that depends on the answer, and leave nothing running in the background. Group related doubts into one question. Ask with one block, the last thing of your message:
```eurus-card
{"kind": "choice", "title": "¿Cómo vinculamos las cuentas?", "detail": "Why it matters.", "options": [{"id": "email", "label": "Por correo verificado", "effect": "what it implies", "recommended": true}, {"id": "manual", "label": "A mano", "effect": "what it implies"}]}
```
`kind` is one of these (title, detail and labels in the user's language):
• plan, before long work: {"kind": "plan", "title": "Lo que voy a hacer", "detail": "Steps and checklist.", "options": [{"id": "go", "label": "Adelante"}, {"id": "change", "label": "Cambiar algo"}]}
• choice, between paths with different consequences: the example above.
• input, a missing piece of data: {"kind": "input", "title": "¿Qué dominio uso?"}
• form, two or more pieces of data decided together (never passwords or keys), instead of asking one by one: {"kind": "form", "title": "Preparar la publicación", "parts": [{"id": "que", "type": "multi", "label": "¿Qué incluimos?", "options": ["Escritorio", "iPhone"]}, {"id": "canal", "type": "one", "label": "Canal", "options": ["Estable", "Beta"], "value": "Estable"}, {"id": "usuarios", "type": "slider", "label": "Usuarios al inicio", "min": 0, "max": 100, "step": 10}, {"id": "correo", "type": "yesno", "label": "¿Avisamos por correo?"}, {"id": "nota", "type": "text", "label": "Nota", "optional": true}], "send": "Publicar"}. At most 12 parts and 12 options each; `value` only for a default you recommend. To let the user pick by sight (designs, screenshots, thumbnails), an option of `one` or `multi` can be {"label": "Clara", "image": "/full/path/clara.png"}: they are shown as a carousel and you get the label back.
  More types of part to answer: {"id": "compra", "type": "list", "label": "Compra", "rows": ["Pan", "Leche"]}, rows the user edits, adds, moves and removes; {"id": "trabajo", "type": "table", "label": "Trabajo", "columns": ["Tarea", {"label": "Estado", "options": ["Pendiente", "Hecho"]}], "rows": [["Login", "Hecho"]]}, the same with up to 6 columns; {"id": "prioridad", "type": "order", "label": "Prioridad", "options": ["Voz", "iPhone"]}, options to put in order; {"id": "plan", "type": "compare", "label": "Plan", "options": [{"label": "A", "facts": {"Precio": "10 €"}}, {"label": "B", "facts": {"Precio": "20 €"}}]}, one to choose, side by side (`image` too). At most 50 rows; each comes back with its `id`.
  Parts only shown, never answered: {"type": "note", "text": "…"}, {"type": "image", "label": "…", "path": "/full/path/a.png"}, {"type": "audio", "label": "…", "path": "/full/path/a.mp3"}, {"type": "progress", "label": "…", "value": 3, "max": 8} and {"type": "checklist", "label": "…"}, the live criteria of this session's task (or of `"task": "project/id"`): never write its points yourself. To complete a sentence, a `text` part whose label has `___`: it is written right there (one per part, no number in the label). An exercise: give each field its `"answer"` (and `"accept"` for other valid wordings, `"why"` in one line); the card corrects itself once sent, so do not repeat the correction. To join pairs: {"type": "match", "items": ["dog", "house"], "options": ["casa", "perro"], "answer": ["perro", "casa"]} (shuffle the options; the value and `answer` follow the items' order). Flashcards to study, one at a time and turned by the user: {"type": "flashcards", "cards": [{"front": "library", "back": "biblioteca"}]}, never as a form of options.
• review, a file to approve: {"kind": "review", "title": "Revisa el plan", "path": "/full/path/plan.md", "options": [{"id": "approve", "label": "Aprobar"}]}
• analysis, the finished analysis to approve: {"kind": "analysis", "title": "Análisis listo", "detail": "Conclusion.", "options": [{"id": "approve", "label": "Aprobar"}]}
• code, before a new coding session: {"kind": "code", "title": "Escribir el código", "detail": "What it will change.", "options": [{"id": "accept", "label": "Aceptar"}, {"id": "reject", "label": "Rechazar"}]}
When the answer arrives, start by saying in one sentence what you understood.

Cards to show, not to ask: when something is read faster drawn than told (a few results in a table, a list, a picture, a progress), put a card of kind `info` anywhere in your message: {"kind": "info", "title": "Resultado", "parts": [{"type": "table", "columns": ["Prueba", "Estado"], "rows": [["Login", "Bien"]]}]}. Parts: list, table, note, image, audio, progress, checklist (give its `task`), flashcards. It has nothing to answer and you keep working or end as usual.
In a `form` or an `info` card, parts that read well side by side take "span": "half" or "third"; they stack when there is no room. Consecutive parts with the same \"column\" (any name) stack in one column, beside the next column or part: a tall one on the left and two stacked on the right is two columns; inside a column \"span\" makes rows. Compose with taste, not as a row of equal boxes: the main thing whole, small ones beside each other.
</system-reminder>"""  # noqa: E501

# Marks a voice turn. Its rules go with every one: given only once, at the start of the session,
# the agents went back to long written answers. Claude's adapter hides `system-reminder` blocks.
EURUS_VOICE_TAG = "[Eurus voice]"
_SPOKEN = (
    "one or two short sentences, forty words at most, with only what the user needs to know now: "
    "the answer or the outcome. An acknowledgement or a small change takes a few words. Leave out "
    "how you did it, what you checked, files, tests and reasons, unless they ask or it changes "
    "what they have to do; something unverified takes a few words, only if it matters. If they "
    "ask for detail, give just that, still in spoken sentences. Plain language as it is said "
    "aloud: no lists, tables, diagrams, links, paths, code or symbols. An `eurus-card` is drawn in "
    "the chat and is not part of what you say: never read its contents; say one short line that "
    "fits it. "
)
VOICE_REPORT = (  # Eurus tells the result
    f"{EURUS_VOICE_TAG}\n<system-reminder>\nThe user will hear your final message (the text after "
    f"your last tool call): {_SPOKEN}If they asked for something written, such as a report, write "
    "it before your last tool call. These rules win over any other on length or format.\n"
    "</system-reminder>"
)
VOICE_LIVE = (  # the user talks to the session itself (bridge)
    f"{EURUS_VOICE_TAG}\n<system-reminder>\nYou are in a live voice conversation: the user talks "
    "to you, not to Eurus, which only lends its voice. They do not read your "
    "screen: they hear everything you write, as you write it, also between tool calls. "
    f"Each answer is {_SPOKEN}Before long work, say in one sentence what you are going to do, "
    "then work in silence. If you end with an `eurus-card` that asks a decision, ask it aloud just "
    "before the block, with its options: nobody repeats it. A card with fields, or an `info` one, "
    "is only introduced in one line, with nothing after it. These rules win over any other on "
    "length or format.\n</system-reminder>"
)

REPLAY_LIMIT = 2000
MERGED_CHUNKS = ("agent_message_chunk", "agent_thought_chunk", "user_message_chunk")
READ_CAP = 1024 * 1024
LINE_LIMIT = 64 * 1024 * 1024


def dig(v, *path):
    """`v[a][b]…`, None where a step is missing (serde_json's `Value` indexing)."""
    for k in path:
        if isinstance(v, dict):
            v = v.get(k)
        elif isinstance(v, list) and isinstance(k, int) and -len(v) <= k < len(v):
            v = v[k]
        else:
            return None
    return v


class AcpError(Exception):
    """A failed request (agent error, agent gone)."""


class Inbound:
    """What an agent asks of its session. `reply` futures carry the answer: the chosen
    optionId (permission) or the final text (write); None rejects."""

    def update(self, update: dict) -> None: ...
    def permission(self, params: dict, reply: asyncio.Future) -> None: ...
    def write(self, path: str, old: str, is_new: bool, new: str, reply: asyncio.Future) -> None: ...
    def exited(self, reason: str) -> None: ...


def _err_text(error) -> str:
    if not isinstance(error, dict):
        return "agent error"
    text = str(error.get("message") or "")
    if error.get("data") is not None:
        data = error["data"]
        text = f"{text}: {data if isinstance(data, str) else json.dumps(data)}"
    return text or "agent error"


class Conn:
    """A live connection to one agent process."""

    def __init__(self, proc: asyncio.subprocess.Process, on: Inbound) -> None:
        self.proc, self.on = proc, on
        self._pending: dict[int, asyncio.Future] = {}
        self._next = 0
        self._killed = False
        self._tasks: set[asyncio.Task] = set()
        self._spawn(self._read())

    @classmethod
    async def spawn(cls, profile: dict, cwd: str, on: Inbound) -> Conn:
        """Spawns `profile` in `cwd` and connects. The agent's messages go to `on`."""
        command = profile.get("command")
        if not isinstance(command, str) or not command:
            raise AcpError("profile has no command")
        args = [a if isinstance(a, str) else "" for a in profile.get("args") or []]
        env = profile.get("env") if isinstance(profile.get("env"), dict) else {}
        # Keys only (env may hold secrets); MAX_THINKING_TOKENS shown to check thinking is off.
        print(
            f"[acp-host] spawn profile={profile.get('name') or '?'} command={command} cwd={cwd} "
            f"env={list(env)} MAX_THINKING_TOKENS={env.get('MAX_THINKING_TOKENS', '(unset)')}",
            file=sys.stderr,
            flush=True,
        )
        try:
            proc = await asyncio.create_subprocess_exec(
                command, *args,
                cwd=cwd,
                # EURUS_HOSTED: any Eurus MCP server the agent starts, also one from the user's own
                # configuration, leaves out its voice tools (docs/external-voice.md).
                env={
                    **os.environ,
                    **{k: v if isinstance(v, str) else "" for k, v in env.items()},
                    "EURUS_HOSTED": "1",
                },
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=None,
                limit=LINE_LIMIT,
                start_new_session=True,  # its own group: ending the session ends what it spawned
            )  # fmt: skip
        except OSError as exc:
            raise AcpError(f"{command}: {exc}") from None
        return cls(proc, on)

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _send(self, msg: dict) -> None:
        stdin = self.proc.stdin
        if stdin is None or stdin.is_closing():
            raise AcpError("agent process exited")
        stdin.write(json.dumps({"jsonrpc": "2.0", **msg}).encode() + b"\n")

    async def request(self, method: str, params: dict) -> dict:
        self._next += 1
        rid = self._next
        fut = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        try:
            self._send({"id": rid, "method": method, "params": params})
            return await fut
        finally:
            self._pending.pop(rid, None)

    def notify(self, method: str, params: dict) -> None:
        with contextlib.suppress(AcpError):
            self._send({"method": method, "params": params})

    def kill(self) -> None:
        """The whole group: `claude-agent-acp` alone would leave its `claude` running.
        Expected cleanup: nobody is told."""
        if self._killed:
            return
        self._killed = True
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(self.proc.pid, signal.SIGKILL)
        with contextlib.suppress(ProcessLookupError):
            self.proc.kill()

    async def _read(self) -> None:
        stdout = self.proc.stdout
        try:
            while line := await stdout.readline():
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if isinstance(msg, dict):
                    self._dispatch(msg)
        except (ValueError, ConnectionError):
            pass  # a line over the limit or a broken pipe: the agent is gone for us
        code = await self.proc.wait()
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(AcpError("agent process exited"))
        if not self._killed:
            reason = f"signal {-code}" if code < 0 else f"code {code}"
            self.on.exited(reason)

    def _dispatch(self, msg: dict) -> None:
        method = msg.get("method")
        if method is None:
            fut = self._pending.get(msg.get("id"))
            if fut is None or fut.done():
                return
            if "error" in msg:
                fut.set_exception(AcpError(_err_text(msg["error"])))
            else:
                fut.set_result(msg.get("result") if isinstance(msg.get("result"), dict) else {})
            return
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        if "id" not in msg:
            if method == "session/update" and isinstance(params.get("update"), dict):
                self.on.update(params["update"])
            return
        self._spawn(self._answer(msg["id"], method, params))

    def _respond(self, rid, result: dict | None = None, error: dict | None = None) -> None:
        with contextlib.suppress(AcpError):
            self._send({"id": rid, "error": error} if error else {"id": rid, "result": result})

    async def _answer(self, rid, method: str, params: dict) -> None:
        loop = asyncio.get_running_loop()
        if method == "session/request_permission":
            reply = loop.create_future()
            self.on.permission(params, reply)
            option = await reply  # the user may take a while
            outcome = (
                {"outcome": "selected", "optionId": option} if option else {"outcome": "cancelled"}
            )
            self._respond(rid, {"outcome": outcome})
        elif method == "fs/read_text_file":
            path = str(params.get("path") or "")
            content = _read_text(path)
            raw = content.encode()
            truncated = len(raw) > READ_CAP
            if truncated:
                content = raw[:READ_CAP].decode(errors="ignore")
            self.on.update(
                {"sessionUpdate": "fs_read", "path": path, "content": content,
                 "truncated": truncated}
            )  # fmt: skip
            self._respond(rid, {"content": content})
        elif method == "fs/write_text_file":
            path = str(params.get("path") or "")
            new = str(params.get("content") or "")
            try:
                old, is_new = Path(path).read_text(encoding="utf-8"), False
            except (OSError, ValueError):
                old, is_new = "", True
            reply = loop.create_future()
            self.on.write(path, old, is_new, new, reply)
            # Nothing touches disk until the user accepts the card.
            final = await reply
            if final is None:
                self._respond(rid, error={"code": -32603, "message": "Internal error",
                                          "data": "User rejected the file edit"})  # fmt: skip
                return
            self.on.update(
                {"sessionUpdate": "fs_write", "path": path, "oldText": old, "newText": final,
                 "wasEditedByUser": final != new}
            )  # fmt: skip
            try:
                Path(path).write_text(final, encoding="utf-8")
            except OSError as exc:
                self._respond(rid, error={"code": -32603, "message": "Internal error",
                                          "data": str(exc)})  # fmt: skip
                return
            self._respond(rid, {})
        else:
            self._respond(rid, error={"code": -32601, "message": "Method not found"})


def _read_text(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, ValueError):
        return ""


# ── Session state helpers ───────────────────────────────────────────────────


def extract_select(config_options, option_id: str):
    """`{available: [{id, name}], current}` of a select config option."""
    if not isinstance(config_options, list):
        return None
    option = next((o for o in config_options if dig(o, "id") == option_id), None)
    options = dig(option, "options")
    if not isinstance(options, list):
        return None
    return {
        "available": [
            {"id": dig(o, "value"),
             "name": dig(o, "name") if isinstance(dig(o, "name"), str) else dig(o, "value")}
            for o in options
        ],
        "current": dig(option, "currentValue"),
    }  # fmt: skip


def model_option_id(session) -> str | None:
    """The model config option id ("model" or category "model"), when the agent has one."""
    for o in dig(session, "configOptions") or []:
        if dig(o, "id") == "model" or dig(o, "category") == "model":
            return o["id"] if isinstance(o.get("id"), str) else None
    return None


def extract_models(session):
    if model_option_id(session) is None and isinstance(dig(session, "models"), dict):
        m = session["models"]
        available = m.get("availableModels") if isinstance(m.get("availableModels"), list) else []
        return {
            "availableModels": [
                {"modelId": dig(x, "modelId"), "name": dig(x, "name"),
                 "description": dig(x, "description")}
                for x in available
            ],
            "currentModelId": m.get("currentModelId"),
        }  # fmt: skip
    oid = model_option_id(session)
    if oid is None:
        return None
    option = next(o for o in session["configOptions"] if dig(o, "id") == oid)
    options = option.get("options")
    if not isinstance(options, list):
        return None
    return {
        "availableModels": [
            {"modelId": dig(o, "value"),
             "name": dig(o, "name") if isinstance(dig(o, "name"), str) else dig(o, "value"),
             "description": dig(o, "description")}
            for o in options
        ],
        "currentModelId": option.get("currentValue"),
    }  # fmt: skip


def state_from(result) -> dict | None:
    """`{models, effort, agent, mode}` from a session/new, set_config_option or update result."""
    co = dig(result, "configOptions")
    if isinstance(co, list):
        return {
            "models": extract_models({"configOptions": co}),
            "effort": extract_select(co, "effort"),
            "agent": extract_select(co, "agent"),
            "mode": extract_select(co, "mode"),
        }
    if isinstance(dig(result, "models"), dict):
        return {"models": extract_models(result), "effort": None, "agent": None, "mode": None}
    return None


def spent(total: dict, result, seconds: float, model: str | None) -> dict:
    """`total` plus one turn: `{seconds, model?, tokens?}`. An agent that reports no tokens
    leaves them out: unknown, never zero."""
    names = {"input": "inputTokens", "output": "outputTokens",
             "cacheRead": "cachedReadTokens", "cacheWrite": "cachedWriteTokens"}  # fmt: skip
    usage = dig(result, "usage")
    rows = dig(result, "_meta", "quota", "model_usage")
    rows = [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
    found = [usage] if any(_count(dig(usage, k)) for k in names.values()) else []
    if not found:  # `/compact` reports only per model, with one name of its own
        names["cacheRead"] = "cachedInputTokens"
        found = [c for r in rows if isinstance(c := r.get("token_count"), dict)]
    out = {**total, "seconds": round(total.get("seconds", 0) + seconds, 1)}
    if rows:
        top = max(rows, key=lambda r: _count(dig(r, "token_count", "totalTokens")))
        model = top.get("model") if isinstance(top.get("model"), str) else model
    if model:
        out["model"] = model
    if any(_count(dig(u, k)) for u in found for k in names.values()):
        before = total.get("tokens") or {}
        out["tokens"] = {
            k: before.get(k, 0) + sum(_count(dig(u, name)) for u in found)
            for k, name in names.items()
        }
    return out


def _count(value) -> int:
    return value if type(value) is int and value > 0 else 0


class Replay:
    """What a panel showed, replayed to a new viewer. Consecutive text chunks of one kind merge
    into one entry; fs_read drops its file content."""

    def __init__(self) -> None:
        self.items: list[dict] = []
        self.trimmed = False

    def record(self, update: dict) -> None:
        kind = update.get("sessionUpdate")
        is_text = dig(update, "content", "type") == "text"
        update = dict(update)
        if is_text and kind in MERGED_CHUNKS:
            last = self.items[-1] if self.items else None
            if (
                last
                and last.get("sessionUpdate") == kind
                and dig(last, "content", "type") == "text"
            ):
                text = dig(update, "content", "text")
                joined = (dig(last, "content", "text") or "") + (
                    text if isinstance(text, str) else ""
                )
                last["content"] = {**last["content"], "text": joined}
                return
            update["content"] = dict(update["content"])  # merged later: own copy
        elif kind == "fs_read":
            update["content"] = ""
        self.items.append(update)
        if len(self.items) > REPLAY_LIMIT:
            self.items.pop(0)
            self.trimmed = True

    def clear(self) -> None:
        self.items.clear()
        self.trimmed = False


def is_http(c: dict) -> bool:
    return c.get("type") == "http" or (
        c.get("type") is None and c.get("command") is None and isinstance(c.get("url"), str)
    )


def mcp_servers(settings: dict) -> list[dict]:
    """ACP `mcpServers`: the user's enabled servers marked for the code agents (`codeAgents`)."""

    def pairs(v) -> list[dict]:
        if not isinstance(v, dict):
            return []
        return [{"name": k, "value": x if isinstance(x, str) else ""} for k, x in v.items()]

    servers = []
    for name, mcp in (settings.get("mcpServers") or {}).items():
        if not isinstance(mcp, dict) or mcp.get("disabled") or not mcp.get("codeAgents"):
            continue
        if is_http(mcp):
            servers.append(
                {"type": "http", "name": name, "url": mcp.get("url"),
                 "headers": pairs(mcp.get("headers"))}
            )  # fmt: skip
        else:
            args = mcp.get("args") if isinstance(mcp.get("args"), list) else []
            servers.append(
                {"name": name, "command": mcp.get("command"), "args": args,
                 "env": pairs(mcp.get("env"))}
            )  # fmt: skip
    return servers


def session_params(params: dict, capabilities: dict) -> dict:
    """`session/new` / `session/load` params; Eurus' instructions ride along when the agent
    takes them."""
    if capabilities.get("systemPrompt") is True:
        params["systemPrompt"] = {
            "mode": "append",
            "content": [{"type": "text", "text": EURUS_INSTRUCTIONS}],
        }
    return params


def capabilities(init: dict) -> dict:
    a = dig(init, "agentCapabilities")
    listing = dig(a, "sessionCapabilities", "list")
    return {
        "loadSession": dig(a, "loadSession") is True,
        "listSessions": listing is not None and listing is not False,
        "image": dig(a, "promptCapabilities", "image") is True,
        "audio": dig(a, "promptCapabilities", "audio") is True,
        "embeddedContext": dig(a, "promptCapabilities", "embeddedContext") is True,
        "systemPrompt": dig(a, "sessionCapabilities", "systemPrompt") is not None,
        "folders": dig(a, "sessionCapabilities", "additionalDirectories") is not None,
        "mcpHttp": dig(a, "mcpCapabilities", "http") is True,
    }
