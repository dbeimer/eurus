"""Client capabilities: `getCapabilities` RPC → LLM tools that call the client back by RPC."""

from __future__ import annotations

import base64
import gzip
import json
import re
from dataclasses import dataclass, field, replace

from jsonschema import validators
from livekit import rtc
from livekit.agents import function_tool
from livekit.agents.llm import ToolError
from loguru import logger

from eurus.agent.contexts import Context, Rule
from eurus.agent.windows import WindowType
from eurus.tools.recall_tool import TOOL_LIMIT

# The spec says 1 s; the desktop client answers slower while its windows are still loading.
HANDSHAKE_TIMEOUT = 3.0
CALL_TIMEOUT = 20.0
# Window tools that act on no open window: `list` reads them all, `show` opens one by type.
WINDOWLESS = {"client_window_list", "client_window_show"}
# `client_window(action, windowId)`: the action is an argument; `show` opens an app window by
# its name (no snapshot target), the rest act on an open window like `client_window_<action>`.
WINDOW_TOOL = "client_window"
ACTION_OF = {"unpin": "pin", "restore": "maximize"}  # the window's `actions` entry they need


def tool_name(namespace: str, name: str) -> str:
    """`client_<namespace>_<name>`; an empty `name` is the namespace's own tool
    (`client_window`: the actions on a window that need only its id)."""
    full = f"client_{namespace}_{name}" if name else f"client_{namespace}"
    return re.sub(r"[^A-Za-z0-9_-]", "_", full)[:64]


def shared_name(client_id: str, namespace: str, name: str) -> str:
    """A shared tool as other clients' speakers see it: the owner's id keeps it apart from a
    native tool of the same namespace and name (docs/client-contexts.md, «Compartidas»)."""
    return tool_name(f"{re.sub(r'[^A-Za-z0-9]', '_', client_id)}_{namespace}", name)


async def fetch_manifest(room, identity: str, attempts: int = 3) -> dict:
    for attempt in range(attempts):
        try:
            raw = await room.local_participant.perform_rpc(
                destination_identity=identity,
                method="getCapabilities",
                payload="",
                response_timeout=HANDSHAKE_TIMEOUT,
            )
            break
        except rtc.RpcError as exc:
            # No ack: a client that just joined may not receive data yet (iOS); a fresh
            # request gets through. Any other error is final.
            if exc.code != rtc.RpcError.ErrorCode.CONNECTION_TIMEOUT or attempt == attempts - 1:
                raise
            logger.info("Capability handshake retry | participant={} | {}", identity, exc)
    # A manifest past the 15 KiB RPC cap travels gzipped and base64-encoded; plain JSON
    # still works for older or smaller clients.
    if raw and not raw.lstrip().startswith("{"):
        raw = gzip.decompress(base64.b64decode(raw)).decode("utf-8")
    manifest = json.loads(raw or "null")
    if not isinstance(manifest, dict) or not isinstance(manifest.get("tools"), list):
        raise ValueError("schema_violation:missing tools")
    return manifest


# Client contract (docs/client-contexts.md, schema in docs/client-manifest.schema.json).
CONTEXT_NAME = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
FORMS = {"desktop", "mobile", "cli"}
SYSTEMS = {"macos", "linux", "windows", "ios", "android"}
RULE_KEYS = re.compile(r"^(ok|code|args\..+)$")


@dataclass
class Manifest:
    """What `parse_manifest` keeps of a client manifest; nothing in it is invalid."""

    tools: list[tuple[str, dict]] = field(default_factory=list)  # (published name, entry)
    shared: list[tuple[str, dict]] = field(default_factory=list)  # (shared name, entry) offered
    client: dict | None = None  # {"id", "form", "os", "version"}
    contexts: list[Context] = field(default_factory=list)  # the client's own
    membership: dict[str, set[str]] = field(default_factory=dict)  # context -> tool names
    rules: list[tuple[str, Rule]] = field(default_factory=list)  # ("activates"|"releases", rule)
    tool_clients: dict[str, frozenset] = field(default_factory=dict)
    extended: bool = False  # uses contexts/context/activates/releases: owns its client_* rules
    window_types: dict[str, WindowType] = field(default_factory=dict)  # docs/windows.md
    state_keys: dict[str, str] = field(default_factory=dict)  # Eurus context -> windows.<type>
    targets: dict[str, frozenset[str] | None] = field(default_factory=dict)  # tool -> types
    warnings: list[str] = field(default_factory=list)


def _clients(value, where: str, warn) -> frozenset | None:
    """`[{"form": "desktop", "os": "*"}]` → {("desktop", "*")}; None means every client."""
    if value is None:
        return None
    try:
        return frozenset((str(c["form"]), str(c["os"])) for c in value)
    except Exception:
        warn(f"{where}: invalid clients {value!r}")
        return None


def parse_manifest(manifest: dict, known_contexts=(), reserved=(), owner: str = "") -> Manifest:
    """Validate a manifest (design D2): invalid entries are dropped with one warning each,
    never raised. `known_contexts` are Eurus's own, which a client may feed but not redefine.
    A tool with `shared: true` also gets a shared alias named after the client id (or `owner`,
    the participant identity, without a `client` block)."""
    out = Manifest()
    warn = out.warnings.append
    names = set(reserved)

    client = manifest.get("client")
    if client is not None:
        if isinstance(client, dict) and client.get("id") and client.get("form"):
            out.client = {k: str(client.get(k) or "") for k in ("id", "form", "os", "version")}
            if out.client["form"] not in FORMS or out.client["os"] not in SYSTEMS:
                warn(f"client: unknown type {out.client['form']}/{out.client['os']}")
        else:
            warn(f"client: invalid {client!r}")

    defined = set(known_contexts)
    for entry in manifest.get("contexts") or []:
        name = entry.get("name") if isinstance(entry, dict) else None
        if not isinstance(name, str) or not CONTEXT_NAME.match(name):
            warn(f"context skipped: invalid name {name!r}")
        elif name in defined:
            warn(f"context skipped: {name} is already defined")
        else:
            defined.add(name)
            state = entry.get("state")
            out.contexts.append(
                Context(
                    name,
                    exclude=frozenset(str(n) for n in entry.get("exclude") or ()),
                    state_key=str(state) if state else None,
                    description=str(entry.get("description") or ""),
                    clients=_clients(entry.get("clients"), f"context {name}", warn),
                )
            )
    out.extended = bool(out.contexts)
    _window_types(manifest, out, set(known_contexts))
    client_id = (out.client or {}).get("id") or owner

    for entry in manifest["tools"]:
        try:
            schema = entry["input_schema"]
            validators.validator_for(schema).check_schema(schema)
            name = tool_name(str(entry["namespace"]), str(entry["name"]))
            str(entry["rpc_method"]), str(entry["description"])
        except Exception as exc:
            warn(f"tool skipped: {entry!r} | {exc}")
            continue
        if name in names:
            warn(f"tool skipped: name collision {name}")
            continue
        names.add(name)
        out.tools.append((name, entry))
        if any(k in entry for k in ("context", "activates", "releases")):
            out.extended = True
        member = entry.get("context") or []
        for context in [member] if isinstance(member, str) else member:
            if context in defined:
                out.membership.setdefault(context, set()).add(name)
            else:
                warn(f"{name}: unknown context {context!r}")
        for kind in ("activates", "releases"):
            for rule in entry.get(kind) or []:
                parsed = _rule(name, rule, defined)
                if isinstance(parsed, str):
                    warn(f"{name}: {kind} rule skipped: {parsed}")
                else:
                    out.rules.append((kind, parsed))
        clients = _clients(entry.get("clients"), name, warn)
        if clients is not None:
            out.tool_clients[name] = clients
        general = name == WINDOW_TOOL or name.startswith("client_window_")
        if out.window_types and general and name not in WINDOWLESS:
            out.targets[name] = None  # a general window action: any type
        elif out.window_types and entry.get("target") == "window":
            contexts = [member] if isinstance(member, str) else member
            out.targets[name] = frozenset(
                t.type for t in out.window_types.values() if t.context in contexts
            )
        _share(out, name, entry, client_id, names)
    return out


def _share(out: Manifest, name: str, entry: dict, client_id: str, names: set[str]) -> None:
    """`shared: true` → an alias with the same contexts, rules, clients and window target as
    the native tool; anything but a boolean is native with a warning."""
    shared = entry.get("shared", False)
    if not isinstance(shared, bool):
        out.warnings.append(f"{name}: shared must be a boolean, got {shared!r}; kept native")
        return
    if not shared:
        return
    alias = shared_name(client_id, str(entry["namespace"]), str(entry["name"]))
    if alias in names:
        out.warnings.append(f"{name}: shared name collision {alias}; kept native")
        return
    names.add(alias)
    description = f"(cliente {client_id}) {entry['description']}"
    out.shared.append((alias, {**entry, "description": description}))
    for tools in out.membership.values():
        if name in tools:
            tools.add(alias)
    out.rules += [(k, replace(rule, tool=alias)) for k, rule in out.rules if rule.tool == name]
    if name in out.tool_clients:
        out.tool_clients[alias] = out.tool_clients[name]
    if name in out.targets:
        out.targets[alias] = out.targets[name]


def _window_types(manifest: dict, out: Manifest, known: set[str]) -> None:
    """`window_types` (add-window-layer D4): a type may link one context, which then follows
    the derived state key `windows.<type>`."""
    warn = out.warnings.append
    own = {c.name: c for c in out.contexts}
    linked: set[str] = set()
    for entry in manifest.get("window_types") or []:
        type_ = entry.get("type") if isinstance(entry, dict) else None
        if not isinstance(type_, str) or not CONTEXT_NAME.match(type_) or type_ in out.window_types:
            warn(f"window type skipped: invalid or repeated {type_!r}")
            continue
        label = " ".join(str(entry.get("label") or type_).split())[:40]
        context = entry.get("context")
        key = f"windows.{type_}"
        if context is not None and context not in known and context not in own:
            warn(f"window type {type_}: unknown context {context!r}")
            context = None
        elif context in linked:
            warn(f"window type {type_}: context {context} is already linked to another type")
            context = None
        elif context in own and own[context].state_key != key:
            warn(f"context {context}: state {own[context].state_key!r} corrected to {key!r}")
            own[context].state_key = key
        elif context in known:
            out.state_keys[context] = key
        if context is not None:
            linked.add(context)
        out.window_types[type_] = WindowType(type_, label, context)


def _rule(tool: str, rule, defined: set[str]) -> Rule | str:
    """A manifest rule as a `Rule`, or why it is invalid."""
    if not isinstance(rule, dict):
        return f"not an object {rule!r}"
    when = rule.get("when") or {}
    contexts = rule.get("contexts")
    if not isinstance(when, dict) or not isinstance(contexts, list) or not contexts:
        return f"invalid {rule!r}"
    for key, value in when.items():
        if not RULE_KEYS.match(str(key)) or isinstance(value, dict | list):
            return f"only equality on ok, code and args.<key> is allowed: {key}={value!r}"
    unknown = [c for c in contexts if c not in defined]
    if unknown:
        return f"unknown contexts {unknown}"
    return Rule(tool, dict(when), frozenset(contexts))


@dataclass
class WindowGuard:
    """What the pre-call guard needs (add-window-layer D7): the tools that act on a window
    (name -> compatible types, None = any), the `WindowState` and what to do with a full
    `client_window_list` reply."""

    targets: dict[str, frozenset[str] | None]
    windows: object  # eurus.agent.windows.WindowState
    on_list: object = None  # async (raw reply) -> None


def wrap_tools(
    room,
    identity: str,
    tools: list[tuple[str, dict]],
    guard: WindowGuard | None = None,
    hook=None,
) -> list:
    """One raw function tool per `parse_manifest` entry. `hook` (`McpManageHook`) runs
    around the tools it `handles`."""
    return [
        _wrap(
            room,
            identity,
            str(e["rpc_method"]),
            name,
            str(e["description"]),
            e["input_schema"],
            guard,
            hook if hook is not None and hook.handles(name) else None,
            native=tool_name(str(e["namespace"]), str(e["name"])),
        )
        for name, e in tools
    ]


def build_tools(room, identity: str, manifest: dict, reserved=()) -> list:
    """One raw function tool per valid manifest entry; invalid entries are skipped."""
    parsed = parse_manifest(manifest, reserved=reserved)
    for warning in parsed.warnings:
        logger.warning("Client manifest | {}", warning)
    return wrap_tools(room, identity, parsed.tools)


async def _call(room, identity, method, payload: dict) -> str:
    return await room.local_participant.perform_rpc(
        destination_identity=identity,
        method=method,
        payload=json.dumps(payload, ensure_ascii=False),
        response_timeout=CALL_TIMEOUT,
    )


async def call_long(room, identity, method, payload: dict) -> str:
    """A client reply over the 15 KiB RPC cap arrives as a ticket {ok, chunks, count}: redeem
    its parts with `rpcChunk {id, index}` and return the whole text."""
    raw = await _call(room, identity, method, payload)
    try:
        ticket = json.loads(raw) if raw.lstrip().startswith("{") else None
    except ValueError:
        return raw
    if not isinstance(ticket, dict) or not isinstance(ticket.get("chunks"), str):
        return raw
    count = ticket.get("count")
    if not isinstance(count, int) or count < 1:
        return raw
    parts = []
    for index in range(count):
        part = await _call(room, identity, "rpcChunk", {"id": ticket["chunks"], "index": index})
        if not part:
            raise ToolError(f"client tool failed: rpcChunk {index}/{count} came back empty")
        parts.append(part)
    return "".join(parts)


RESULT_CAP = TOOL_LIMIT  # what the model sees of a client reply; the rest is in `recall`


def _target(
    guard: WindowGuard, identity: str, name: str, arguments: dict, native: str | None = None
) -> dict | str:
    """Arguments with the resolved `windowId`, or the JSON reply when there is no valid
    target: Eurus never acts on a window outside its snapshot. `native` is the tool's own
    name when `name` is its shared alias."""
    general = guard.targets[name] is None
    action = (native or name).removeprefix("client_window_") if general else None
    if (native or name) == WINDOW_TOOL:
        action = ACTION_OF.get(arguments.get("action"), arguments.get("action"))
    window = guard.windows.resolve_target(
        identity, arguments.get("windowId") or None, guard.targets[name], action
    )
    if isinstance(window, str):
        return json.dumps({"ok": False, "code": window})
    return {**arguments, "windowId": window.id}


def _wrap(
    room, identity, rpc_method, name, description, schema, guard=None, hook=None, native=None
):
    async def invoke(raw_arguments: dict) -> str:
        from eurus.tools.recall_tool import offload

        arguments = raw_arguments
        opens = (native or name) == WINDOW_TOOL and raw_arguments.get("action") == "show"
        if guard is not None and name in guard.targets and not opens:
            arguments = _target(guard, identity, name, raw_arguments, native)
            if isinstance(arguments, str):
                return arguments
        if hook is not None:
            arguments = await hook.before(name, arguments)
            if isinstance(arguments, str):
                return arguments
        try:
            raw = await call_long(room, identity, rpc_method, arguments)
        except ToolError:
            raise
        except Exception as exc:
            raise ToolError(f"client tool failed: {exc}") from None
        if guard is not None and guard.on_list and (native or name) == "client_window_list":
            if not arguments.get("type"):  # a filtered list is not the whole snapshot
                await guard.on_list(raw)
        if hook is not None:
            raw = await hook.after(
                name, arguments, raw, lambda m, p: call_long(room, identity, m, p)
            )
        return offload(raw, limit=RESULT_CAP)

    return function_tool(
        invoke, raw_schema={"name": name, "description": description, "parameters": schema}
    )
