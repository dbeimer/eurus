"""Tool contexts: which tools the model sees, as data (design D1, D2, D7, D8).

A context names its tools, the tools it hides while active (`exclude`), the rules that
activate or release it from a tool call, an optional external state key, a local `hold` and
an `on_release`. `ContextRegistry` keeps the active set; `resolve()` turns candidate tool
names into the names to publish. Stdlib only: `EurusVoiceAgent.rebuild()` publishes.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

SKILL_PREFIX = "skill:"  # a loaded skill's context: its SKILL.md `tools:`, published directly
LOADED = "loaded"  # the tools the model loaded itself (`tool_load`)
STATE_GONE = "state_gone"  # error code a context tool returns when its state no longer exists


@dataclass(frozen=True)
class Rule:
    tool: str  # published tool name
    when: Mapping[str, object] = field(default_factory=dict)  # "args.<key>", "ok", "code"
    contexts: frozenset[str] = frozenset()


@dataclass
class Context:
    name: str
    tools: frozenset[str] = frozenset()
    exclude: frozenset[str] = frozenset()
    activates: tuple[Rule, ...] = ()
    releases: tuple[Rule, ...] = ()
    state_key: str | None = None  # e.g. "acp_sessions": an external state signal
    hold: Callable[[], bool] | None = None  # local state that defers the release
    on_release: Callable[[], Awaitable[None]] | None = None
    description: str = ""  # a client context's own line for the prompt
    clients: frozenset[tuple[str, str]] | None = None  # (form, os) with "*"; None = all
    owner: str | None = None  # participant that declared it; None = Eurus
    transient: bool = False  # exists only while loaded (`tool_load`, a skill's `tools:`)


def _fits(clients: frozenset[tuple[str, str]] | None, client: tuple[str, str] | None) -> bool:
    """Client-type filter (client-context-protocol D4): no type or no limit → applies."""
    if clients is None or client is None:
        return True
    form, os_ = client
    return any(f in ("*", form) and o in ("*", os_) for f, o in clients)


def _match(when: Mapping[str, object], arguments: Mapping, ok: bool, code: object) -> bool:
    for key, expected in when.items():
        if key.startswith("args."):
            actual = arguments.get(key[5:])
        elif key == "ok":
            actual = ok
        elif key == "code":
            actual = code
        else:
            raise ValueError(f"unknown rule key {key!r}")
        if actual != expected:
            return False
    return True


def _outcome(output: object, is_error: bool) -> tuple[bool, object]:
    """`ok` is false on an error or on a JSON output with `"ok": false`; `code` is its `code`."""
    ok, code = not is_error, None
    if isinstance(output, str) and output.lstrip().startswith("{"):
        try:
            data = json.loads(output)
        except ValueError:
            return ok, None
        if isinstance(data, dict):
            # The desktop ACP tools answer {"success": false, "error": ...} on failure.
            if data.get("ok") is False or data.get("success") is False:
                ok = False
            code = data.get("code")
    return ok, code


class ContextRegistry:
    def __init__(self) -> None:
        self.contexts: dict[str, Context] = {}
        self.active: set[str] = set()
        self.pending: set[str] = set()  # released, waiting for apply_pending()
        self.last_cause = ""
        self._activated_at: dict[str, float] = {}
        self._state: dict[tuple[str, str], tuple[int | None, float]] = {}
        self._warned: set[str] = set()
        self.client: tuple[str, str] | None = None  # (form, os) of the client in charge
        self.tool_clients: dict[str, frozenset[tuple[str, str]]] = {}

    # ── declaration ──────────────────────────────────────────────────────────

    def register(self, context: Context) -> None:
        self.contexts[context.name] = context

    def unregister(self, name: str) -> None:
        self.contexts.pop(name, None)
        self.active.discard(name)
        self.pending.discard(name)

    def assign(self, name: str, tools: Iterable[str]) -> None:
        """Add tools to a context (MCP servers with `context`)."""
        context = self.contexts[name]
        context.tools = context.tools | frozenset(tools)

    def attach_client(self, owner: str, manifest) -> None:
        """Register what a client manifest declares (`client_tools.Manifest`). An extended
        manifest owns the `client_*` entries of Eurus's contexts: its own replace the table."""
        if manifest.extended:
            for context in self.contexts.values():
                if context.owner is not None:
                    continue
                context.tools = frozenset(n for n in context.tools if not n.startswith("client_"))
                own = lambda rules: tuple(r for r in rules if not r.tool.startswith("client_"))  # noqa: E731
                context.activates, context.releases = own(context.activates), own(context.releases)
        for context in manifest.contexts:
            context.owner = owner
            self.register(context)
        for name, tools in manifest.membership.items():
            self.assign(name, tools)
        for kind, rule in manifest.rules:
            context = self.contexts[min(rule.contexts)]  # evaluate() reads every context
            setattr(context, kind, (*getattr(context, kind), rule))
        self.tool_clients.update(manifest.tool_clients)
        for name, key in manifest.state_keys.items():
            self.contexts[name].state_key = key  # a window type follows its derived count

    def detach_client(self, owner: str) -> None:
        """A client left: its contexts cease to exist and its state values are dropped."""
        for name in [n for n, c in self.contexts.items() if c.owner == owner]:
            self.unregister(name)
        self.forget(owner)

    @property
    def names(self) -> list[str]:
        return sorted(self.contexts)

    # ── changes ──────────────────────────────────────────────────────────────

    def activate(self, names: Iterable[str], cause: str) -> set[str]:
        """Activate now; returns the contexts that were not active (unknown names are ignored,
        so a context whose tools do not exist in this session still activates)."""
        added = set()
        for name in names:
            was_pending = name in self.pending
            self.pending.discard(name)
            if name in self.active and not was_pending:
                continue
            self.active.add(name)
            self._activated_at[name] = time.monotonic()
            if not was_pending:
                added.add(name)
        if added:
            self.last_cause = cause
        return added

    def release(self, names: Iterable[str], cause: str) -> set[str]:
        """Mark as leaving; the exit takes effect at `apply_pending()` (design D7)."""
        marked = {n for n in names if n in self.active and n not in self.pending}
        self.pending |= marked
        if marked:
            self.last_cause = cause
        return marked

    async def apply_pending(self) -> set[str]:
        """Make pending exits effective, unless held; runs each `on_release` once."""
        removed = set()
        for name in sorted(self.pending):
            context = self.contexts.get(name)
            if context is not None and context.hold is not None and context.hold():
                continue
            self.pending.discard(name)
            self.active.discard(name)
            removed.add(name)
            if context is not None and context.on_release is not None:
                try:
                    await context.on_release()
                except Exception:
                    logger.exception("on_release failed | context=%s", name)
        return removed

    def reset(self) -> None:
        """Every context leaves at once; `on_release` does not run (the reset clears itself).
        Transient contexts (loaded tools) exist only while loaded: they go too."""
        for name in [n for n, c in self.contexts.items() if c.transient]:
            del self.contexts[name]
        self.active.clear()
        self.pending.clear()
        self._activated_at.clear()
        self._state.clear()
        self.last_cause = "reset"

    # ── rules ────────────────────────────────────────────────────────────────

    def evaluate(self, tool: str, arguments: Mapping, output: object, is_error: bool) -> bool:
        """Apply the rules of every context to one finished call; True when anything changed.
        A failing rule counts as "no match" and is logged (design D2)."""
        ok, code = _outcome(output, is_error)
        activate, release = set(), set()
        for context in self.contexts.values():
            for rule in context.activates:
                if rule.tool == tool and ok and self._safe_match(rule, arguments, ok, code):
                    activate |= rule.contexts
            for rule in context.releases:
                if rule.tool == tool and self._safe_match(rule, arguments, ok, code):
                    release |= rule.contexts
        changed = bool(self.activate(activate, tool)) if activate else False
        if release:
            changed = bool(self.release(release, tool)) or changed
        return changed

    def _safe_match(self, rule: Rule, arguments: Mapping, ok: bool, code: object) -> bool:
        try:
            return _match(rule.when, arguments or {}, ok, code)
        except Exception:
            logger.exception("rule failed | tool=%s when=%r", rule.tool, dict(rule.when))
            return False

    def set_state(self, owner: str, key: str, value: object) -> bool:
        """An external state signal (design D8): > 0 activates, all 0 release, None is
        unknown. A 0 older than the activation does not undo it. True when anything changed."""
        if value is not None and (
            not isinstance(value, int) or isinstance(value, bool) or value < 0
        ):
            if key not in self._warned:
                self._warned.add(key)
                logger.warning("invalid state value | key=%s value=%r", key, value)
            value = None
        now = time.monotonic()
        self._state[(owner, key)] = (value, now)
        values = [(v, t) for (o, k), (v, t) in self._state.items() if k == key and v is not None]
        if not values:
            return False
        targets = [c.name for c in self.contexts.values() if c.state_key == key]
        if any(v > 0 for v, _ in values):
            return bool(self.activate(targets, key))
        latest = max(t for _, t in values)
        stale = [n for n in targets if self._activated_at.get(n, 0) > latest]
        return bool(self.release([n for n in targets if n not in stale], key))

    def forget(self, owner: str) -> None:
        """Drop one participant's state values (it left)."""
        for pair in [p for p in self._state if p[0] == owner]:
            del self._state[pair]

    # ── publication ──────────────────────────────────────────────────────────

    def resolve(self, candidates: Iterable[str]) -> set[str]:
        """Names to publish: general ones plus those of active contexts, minus the union of
        `exclude` of the active contexts. A context pending release still counts as active."""
        candidates = {n for n in candidates if _fits(self.tool_clients.get(n), self.client)}
        specific, allowed, excluded = set(), set(), set()
        for context in self.contexts.values():
            specific |= context.tools
            if context.name in self.active and _fits(context.clients, self.client):
                allowed |= context.tools
                excluded |= context.exclude
        return {n for n in candidates if (n not in specific or n in allowed) and n not in excluded}


# ── Initial classification (design D3) ───────────────────────────────────────

CODE_TOOLS = (
    "acp_send",
    "acp_session",
    "acp_outbox",
    "acp_set_option",
    "bridge",
)
# `client_acp_close_panel_content` stays general: `code` excludes it while active.
# `acp_list_history` and `acp_read_last_turns` are general too: they find the
# session to load, so they cannot wait for one to be open. So is `acp_restart_host`.
PDF_TOOLS = ("pdf_comments", "reading")
# `client_window` (close) is never excluded: closing by id is an asked action and the window
# guard stops mistakes (add-window-layer D11).
DEFAULT_EXCLUDE: dict[str, tuple[str, ...]] = {
    "code": ("client_acp_close_panel_content",),
    "pdf": ("client_content_close_by_source",),
}


PROJECT = frozenset({"project"})


def _gone(tools: Iterable[str], context: str) -> tuple[Rule, ...]:
    return tuple(Rule(t, {"code": STATE_GONE}, frozenset({context})) for t in tools)


def default_contexts(exclude: Mapping[str, Iterable[str]] | None = None) -> list[Context]:
    """The table of design D3. `exclude` replaces a context's exclusion list (config);
    without it nothing is excluded until the configuration is read."""
    exclude = exclude or {}
    ex = lambda name: frozenset(exclude.get(name, ()))  # noqa: E731
    return [
        Context(
            "code",
            frozenset(CODE_TOOLS),
            ex("code"),
            activates=(
                Rule("acp_create_session", {"ok": True}, frozenset({"code"})),
                Rule("acp_load_session", {"ok": True}, frozenset({"code"})),
            ),
            releases=_gone(CODE_TOOLS, "code"),
            state_key="acp_sessions",
        ),
        Context("permission", frozenset({"permission_choose", "permission_describe"})),
        Context("approval", frozenset({"action_approve"})),
        Context("reading", frozenset({"reading"}), ex("reading")),
        Context(
            "pdf",
            frozenset(PDF_TOOLS),
            ex("pdf"),
            activates=(Rule("client_content_show", {"args.type": "pdf"}, frozenset({"pdf"})),),
            releases=_gone(("pdf_comments",), "pdf"),
            state_key="windows.pdf",  # derived from the window snapshot (add-window-layer)
        ),
        Context(
            "admin",
            frozenset({"skill_manage", "flow_manage", "client_app_restart"}),
            ex("admin"),
        ),
        # A project card is loaded (add-active-project-context D4): no tools of its own, it
        # marks the state for rebuild() and TOOL_CONTEXT. The agent activates it with the card
        # as cause; these rules only document the trigger.
        Context(
            "project",
            activates=(Rule("project", {"args.action": "activate", "ok": True}, PROJECT),),
            releases=(Rule("project", {"args.action": "deactivate"}, PROJECT),),
        ),
    ]


CONTEXT_NAMES: tuple[str, ...] = tuple(c.name for c in default_contexts())
# Contexts the model may enter by itself, in the order the guidance lists them.
ENABLEABLE: tuple[str, ...] = ("code", "pdf", "reading", "admin")
