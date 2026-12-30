"""Tool search: the model sees a few core tools plus the ones each request needs.

With `tool_search.enabled`, `rebuild()` publishes only the core tools, the tools of the
active contexts and two meta tools (`tool_call`, `tool_find`). Every other tool, skill and
flow is *discoverable*: when a task needs one, the model calls `tool_find`, which looks it
up in the capability index (`eurus/application/capability_index.py`: words and local
embeddings, no LLM) and returns compact signatures, and runs it with `tool_call`. Nothing
is added to a request the model did not search for. Tool calls of earlier user turns are
left out of each request, so the model sees what was asked and what was answered. See
docs/tool-search.md.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable, Mapping
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any

from livekit.agents import llm

from eurus.adapters.observability.logging import logger
from eurus.application.capability_index import (
    STATE_KEYS,
    Capability,
    CapabilityIndex,
    ToolGraph,
)
from eurus.application.proactive import TAG
from eurus.config import paths
from eurus.tools.recall_tool import refer

EXAMPLES_PATH = paths.PACKAGE_DIR / "config/tool_examples.json"  # shipped, own tools
LEARNED_PATH = paths.PROJECT_DIR / "storage/tool_examples.json"  # generated at runtime
VECTORS_DIR = paths.PROJECT_DIR / "storage/tool_vectors"  # embeddings cache, per model
META_TOOLS = frozenset({"tool_call", "tool_find", "tool_load"})
FIND_MIN = 5  # tool_find returns at least this many matches, whatever `count` asks
BLOCK_TAG = "tools_for_this_request"

# Declared follow-ups (the graph links them): a tool usually used right after another one.
FOLLOWS: tuple[tuple[str, str], ...] = (
    ("client_canvas_show", "client_canvas_write"),
    ("acp_create_session", "acp_send"),
    ("acp_list_history", "acp_load_session"),
    ("client_mcp_add", "client_mcp"),
    ("flow", "flow_run"),
    ("terminal_open", "terminal_read"),
    ("skills_list", "skill_view"),
    ("skill_view", "skill_run"),
    ("client_content_show", "reading"),
    ("script_run", "web_search"),
)

EXAMPLES_PROMPT = """\
You write search metadata for the tools of a Spanish-speaking voice assistant.
For each tool below, write 4 short, varied things a user might SAY in colloquial Spanish to
get it used (do not translate the description) and 3-6 Spanish keywords.
Answer only with JSON: {{"<tool name>": {{"examples": [...], "keywords": [...]}}, ...}}

{tools}"""


def _load(path: Path) -> dict[str, dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def schema_of(tool) -> dict:
    from eurus.adapters.livekit.tool_server import schema_of as _schema_of

    return _schema_of(tool)


def capability(tool, context: str | None, examples: Mapping[str, dict]) -> Capability:
    schema = schema_of(tool)
    props = schema["parameters"].get("properties", {})
    meta = examples.get(schema["name"], {})
    return Capability(
        schema["name"],
        schema["description"],
        params={k: str(v.get("description", "")) for k, v in props.items()},
        context=context,
        keywords=tuple(meta.get("keywords", ())),
        examples=tuple(meta.get("examples", ())),
    )


def skill_capabilities(examples: Mapping[str, dict]) -> list[Capability]:
    from eurus.tools.skills_tool import _listed

    out = []
    for skill in _listed():
        name = f"skill:{skill['_folder']}"
        meta = examples.get(name, {})
        out.append(
            Capability(
                name,
                f"Skill (a saved procedure): {skill.get('description', '')}",
                kind="skill",
                origin="skill",
                keywords=tuple(meta.get("keywords", ())),
                examples=tuple(meta.get("examples", ())),
            )
        )
    return out


def param_line(name: str, spec: Mapping[str, Any], required: set[str]) -> str:
    """`name: type` with the enum or `?` when optional: `windowId: flows|context`."""
    kind = spec.get("type", "")
    if isinstance(kind, list):
        kind = "|".join(k for k in kind if k != "null")
    if "enum" in spec:
        kind = "|".join(str(e) for e in spec["enum"][:8])
    return f"{name}{'' if name in required else '?'}: {kind or 'any'}"


GUIDED_HITS = 3  # ponytail: only the top hits bring their guidance; more if they miss it


def render(
    hits: list[Capability], schemas: Mapping[str, dict], guidance: Mapping[str, str] = {}
) -> str:
    """What tool_find returns: one line per hit, then the guidance of the top hits that have
    one (it is not in the system prompt while the tool is not published)."""
    lines = []
    for cap in hits:
        if cap.kind == "skill":
            folder = cap.name.split(":", 1)[1]
            lines.append(f"- {cap.signature()} → skill_view(skill_name='{folder}')")
            continue
        params = schemas.get(cap.name, {}).get("parameters", {})
        required = set(params.get("required", ()))
        args = ", ".join(
            param_line(k, v, required) for k, v in params.get("properties", {}).items()
        )
        desc = cap.signature().split("): ", 1)[-1]
        lines.append(f"- {cap.name}({args}): {desc}")
    notes = dict.fromkeys(guidance[c.name] for c in hits[:GUIDED_HITS] if c.name in guidance)
    return (
        f"<{BLOCK_TAG}>\n" + "\n".join(lines) + "\nRun one with tool_call(name, arguments). "
        "If none fits, tool_find(query) with other words.\n"
        + "".join(f"\n{n.strip()}\n" for n in notes)
        + f"</{BLOCK_TAG}>"
    )


def unwrap(name: str, arguments: Mapping) -> tuple[str, Mapping]:
    """The tool a `tool_call` ran, with its arguments, so context rules see the real call
    (`acp_load_session` activates `code` whether the model called it directly or not)."""
    if name != "tool_call":
        return name, arguments
    inner, args = arguments.get("name"), arguments.get("arguments") or {}
    if not isinstance(inner, str) or not isinstance(args, dict):
        return name, arguments
    if inner.startswith("skill:"):
        return "skill_view", {"skill_name": inner.split(":", 1)[1]}
    return inner, args


ATTACHED = "eurus_attached"  # `extra` key of a user-role message Eurus adds (an image a tool
# returned, attachment names): it is not the user speaking, so it starts no turn.
NOTICE = "eurus_notice"  # `extra` key of the user-role message that keeps a notice:
# {"keys": [...], "about": who and what, "told": whether the user heard it whole}.


def user_spoke(item) -> bool:
    """A user turn: not what Eurus adds with that role."""
    extra = getattr(item, "extra", None) or {}
    return (
        item.type == "message"
        and item.role == "user"
        and not extra.get(ATTACHED)
        and not extra.get(NOTICE)
    )


def strip_old_tool_calls(chat_ctx):
    items = chat_ctx.items
    last_user = next((i for i in range(len(items) - 1, -1, -1) if user_spoke(items[i])), None)
    if last_user is None:
        return chat_ctx
    told = next(
        (
            i
            for i in range(last_user - 1, -1, -1)
            if items[i].type == "message" and items[i].role == "assistant"
        ),
        0,
    )
    untold = {i.call_id for i in items[told:last_user] if i.type == "function_call_output"}
    old = [
        i
        for i, item in enumerate(items[:last_user])
        if item.type in ("function_call", "function_call_output") and item.call_id not in untold
    ]
    if not old:
        return chat_ctx
    chat_ctx = chat_ctx.copy()
    drop = set(old)
    chat_ctx.items[:] = [item for i, item in enumerate(chat_ctx.items) if i not in drop]
    return chat_ctx


# Live lists: asked again whenever needed and delivered whole; only the last answer is current.
LISTS = {
    ("task", "list"): "Lista de tareas consultada",
    ("task", "show"): "Tarea consultada",
    ("task", "check"): "Comprobación de la tarea consultada",
    ("acp_session", "list"): "Lista de sesiones consultada",
    ("state", ""): "Estado consultado",  # eurus.agent.live: no action, its `part` is the ref
}
# Published whatever the core list says. `hand_over` changes the agent: not through `tool_call`.
ALWAYS = META_TOOLS | {"state", "hand_over"}
STALE_LIMIT = 20_000  # characters already told before a batch goes: each one costs the cache
STALE_NOTE = "ya no vale: vuelve a consultarla"
TOLD = "ya dicho"
TOLD_TURNS = 2  # user turns a told result stays whole: they may still be asking about it
INDEX_MIN = 300  # shorter than this it stays as it is: the line would not save anything
ARG_HEAD = 160  # of a long argument Eurus wrote (an order to an agent)
# Item id → what stays of it (an output's or notice's line, a call's arguments). Written once:
# a batch already gone stays the same in every later request, whatever else changes.
# ponytail: process-wide and never emptied, like `recall`'s store; short lines, one call.
_index: dict[str, str] = {}


def live_list(name: str, arguments: Any) -> tuple[str, str, str] | None:
    """What a call asked for, if it is a live list: (tool, action, ref)."""
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments or "{}")
        except ValueError:
            return None
    if not isinstance(arguments, dict):
        return None
    name, args = unwrap(name, arguments)
    action = args.get("action") or ""
    if not isinstance(action, str) or (name, action) not in LISTS:
        return None
    # ponytail: the ref as written; the same task named in two ways keeps both answers.
    return name, action, "" if action == "list" else str(args.get("ref") or args.get("part") or "")


def without_empty(value):
    """`value` without its empty fields (null, false, "", [], {}); every list element stays."""
    if isinstance(value, dict):
        return {
            k: without_empty(v)
            for k, v in value.items()
            if not (v is None or v is False or v in ("", [], {}))
        }
    return [without_empty(v) for v in value] if isinstance(value, list) else value


def _answered(item) -> bool:
    """A real answer: a failed or cancelled query does not replace the one before."""
    try:
        data = json.loads(item.output)
    except ValueError:
        return False
    return (
        not item.is_error
        and isinstance(data, dict)
        and data.get("ok") is not False
        and data.get("success") is not False
    )


def calls_open(items: list) -> bool:
    """In the middle of a turn (a tool just answered) or with a call still running."""
    outputs = {i.call_id: i.output for i in items if i.type == "function_call_output"}
    calls = {i.call_id for i in items if i.type == "function_call"}
    return bool(
        (items and items[-1].type == "function_call_output")
        or calls - set(outputs)
        or STILL_RUNNING in outputs.values()
    )


def told_line(at: float, about: str, text: str) -> str:
    """What stays of something the user already heard; `recall` gives the rest by its ref."""
    when = datetime.fromtimestamp(at).strftime("%H:%M")
    if len(text) < INDEX_MIN:
        return f"{when} · {about} · {TOLD}: {text}"
    return f"{when} · {about} · {TOLD} · ref {refer(text)}"


def notice_index(item):
    """A told notice's message as its line of the index."""
    line = f"{TAG} {told_line(item.created_at, item.extra[NOTICE]['about'], item.text_content)}"
    return item.model_copy(update={"content": [line], "extra": {NOTICE: {"indexed": True}}})


def _arguments(call) -> dict:
    try:
        args = json.loads(call.arguments or "{}")
    except ValueError:
        return {}
    return args if isinstance(args, dict) else {}


def _about(call) -> str:
    """`task show demo/x`: the tool and its first short arguments."""
    name, args = unwrap(call.name, _arguments(call))
    words = [v for v in args.values() if isinstance(v, str) and 0 < len(v) <= 60]
    return " ".join([name, *words[:3]])


def _long_texts(value) -> list[str]:
    if isinstance(value, str):
        return [value] if len(value) >= INDEX_MIN else []
    if isinstance(value, dict | list):
        inner = value.values() if isinstance(value, dict) else value
        return [t for v in inner for t in _long_texts(v)]
    return []


def _shortened(value):
    if isinstance(value, dict):
        return {k: _shortened(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_shortened(v) for v in value]
    if isinstance(value, str) and len(value) >= INDEX_MIN:
        return f"{value[:ARG_HEAD]}… [ref {refer(value)}]"
    return value


def _spent(items: list) -> list[tuple[Any, int, Callable[[], str]]]:
    """(item, characters it takes, what stays of it) for what is no longer needed whole:
    - a live list a later answer made out of date;
    - a result Eurus told without being interrupted, `TOLD_TURNS` user turns ago;
    - the long arguments of a call that old;
    - a notice the user heard whole."""
    calls = {i.call_id: i for i in items if i.type == "function_call"}
    answered = {i.call_id for i in items if i.type == "function_call_output"}
    out: list[tuple[Any, int, Callable[[], str]]] = []
    current: set[tuple] = set()  # live lists with a later answer
    turns, told = 0, None  # going back: user turns after the item; was its reply heard whole?
    for item in reversed(items):
        if user_spoke(item):
            turns, told = turns + 1, None
        elif item.type == "message":
            notice = (item.extra or {}).get(NOTICE)
            if notice:
                told = None  # the replies after it tell the notice, not the results before
                if notice.get("told") and len(item.text_content or "") >= INDEX_MIN:
                    line = partial(lambda i: notice_index(i).text_content, item)
                    out.append((item, len(item.text_content), line))
            elif item.role == "assistant" and (item.interrupted or item.text_content):
                told = told is not False and not item.interrupted
        elif item.type == "function_call" and turns >= TOLD_TURNS and item.call_id in answered:
            args = _arguments(item)
            if long := sum(map(len, _long_texts(args))):
                line = partial(lambda a: json.dumps(_shortened(a), ensure_ascii=False), args)
                out.append((item, long, line))
        elif item.type == "function_call_output" and (call := calls.get(item.call_id)):
            key = live_list(call.name, call.arguments)
            answer = key is not None and _answered(item)
            if len(item.output) >= INDEX_MIN:
                if answer and key in current:
                    out.append((item, len(item.output), partial(_stale, key, item)))
                elif (
                    told
                    and turns >= TOLD_TURNS
                    # A skill's body is the procedure Eurus is following, not something to tell.
                    and unwrap(call.name, _arguments(call))[0] != "skill_view"
                ):
                    line = partial(told_line, item.created_at, _about(call), item.output)
                    out.append((item, len(item.output), line))
            if answer:
                current.add(key)
    return out


def _stale(key: tuple[str, str, str], item) -> str:
    name, action, ref = key
    at = datetime.fromtimestamp(item.created_at).strftime("%H:%M")
    return LISTS[name, action] + (f" ({ref})" if ref else "") + f" a las {at}, {STALE_NOTE}"


def index_told(chat_ctx, *, more: bool = True):
    """The history with what was already told as an index: one line each, with the ref `recall`
    takes. In batches of `STALE_LIMIT`; `more=False` only applies the ones already gone."""
    items = chat_ctx.items
    if more:
        spent = [s for s in _spent(items) if s[0].id not in _index]
        if sum(size for _, size, _ in spent) >= STALE_LIMIT:
            _index.update({item.id: line() for item, _, line in reversed(spent)})
            logger.info("history index | items={} chars={}", len(spent), sum(s[1] for s in spent))
    if not indexed(items):
        return chat_ctx
    chat_ctx = chat_ctx.copy()
    chat_ctx.items[:] = [_as_indexed(i) if i.id in _index else i for i in chat_ctx.items]
    return chat_ctx


def _as_indexed(item):
    line = _index[item.id]
    if item.type == "message":
        return item.model_copy(update={"content": [line]})
    return item.model_copy(update={"arguments" if item.type == "function_call" else "output": line})


def indexed(items: list) -> set[str]:
    """Ids of the items `index_told` keeps as a line."""
    return {i.id for i in items if i.id in _index}


STILL_RUNNING = (
    "still running: you started it in the reply the user just interrupted; its result comes later"
)


def with_running_calls(chat_ctx, running):
    if not running:
        return chat_ctx
    chat_ctx = chat_ctx.copy()
    items = chat_ctx.items
    at = next(
        (
            i
            for i in range(len(items) - 1, -1, -1)
            if items[i].type == "message" and items[i].role == "user"
        ),
        len(items),
    )
    calls, outputs = [], []
    for n, (name, args) in enumerate(running):
        call_id = f"running_{n}"
        calls.append(
            llm.FunctionCall(
                call_id=call_id, name=name, arguments=json.dumps(args, ensure_ascii=False)
            )
        )
        outputs.append(
            llm.FunctionCallOutput(call_id=call_id, name=name, output=STILL_RUNNING, is_error=False)
        )
    items[at:at] = calls + outputs
    return chat_ctx


class ToolSearch:
    """Index of the discoverable capabilities, rebuilt when the candidates change."""

    def __init__(
        self,
        options: Mapping[str, Any],
        *,
        embedder_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.options = dict(options)
        self.core = frozenset(self.options["core"])
        self.locked = frozenset(self.options["locked"])
        self._embedder_factory = embedder_factory
        self._embedder = None
        self._key: tuple | None = None
        self.index: CapabilityIndex | None = None
        self.schemas: dict[str, dict] = {}
        self.tools: dict[str, Any] = {}
        self.guidance: dict[str, str] = {}  # discoverable tool → its guidance (agent sets it)
        self._cache: dict[tuple[str, frozenset], list[Capability]] = {}
        self._learning: asyncio.Task | None = None
        self._dense: asyncio.Task | None = None
        self.on_ready: Callable[[], None] | None = None  # the agent republishes its tools

    @property
    def enabled(self) -> bool:
        return bool(self.options.get("enabled"))

    @property
    def ready(self) -> bool:
        """On and with its index: until then (model downloading or loading, or missing) the
        agent publishes every tool, as with the search off. Never a words-only search."""
        return self.enabled and self.index is not None

    def close(self) -> None:
        """Stop the background work (hybrid index, example learning) of a replaced index."""
        for task in (self._dense, self._learning):
            if task is not None and not task.done():
                task.cancel()

    def keep_embedder(self, old: ToolSearch) -> None:
        """Reuse the model `old` already loaded when the embeddings settings are the same."""
        if old.options.get("embeddings_id") == self.options.get("embeddings_id"):
            self._embedder = old._embedder

    def published(self, names: set[str], contexts: Mapping[str, Any], active) -> set[str]:
        """What `rebuild()` publishes out of the context registry's choice: core tools, the
        tools of the active contexts and the meta tools."""
        live = set().union(*(contexts[c].tools for c in active if c in contexts))
        return {n for n in names if n in self.core or n in live or n in ALWAYS}

    def discoverable(
        self,
        candidates: Mapping[str, Any],
        names: set[str],
        tools_off,
        contexts: Mapping[str, Any],
        active,
    ) -> dict[str, Any]:
        """Candidates the model can reach with `tool_call`: not published already, not off,
        and outside a locked context (`admin`) unless that context is active."""
        locked = set().union(
            *(contexts[c].tools for c in self.locked if c in contexts and c not in active)
        )
        excluded = set().union(*(contexts[c].exclude for c in active if c in contexts))
        return {
            n: t
            for n, t in candidates.items()
            if n not in names
            and n not in tools_off
            and n not in locked
            and n not in excluded
            and n not in META_TOOLS
        }

    def refresh(self, tools: Mapping[str, Any], contexts: Mapping[str, Any]) -> None:
        """Rebuild the index if the discoverable set changed (names or objects)."""
        key = (frozenset((n, id(t)) for n, t in tools.items()), self._skills_stamp())
        if key == self._key:
            return
        self._key = key
        context_of = {}
        for c in contexts.values():
            for n in c.tools:
                context_of.setdefault(n, c.name)
        examples = {**_load(EXAMPLES_PATH), **_load(LEARNED_PATH)}
        caps = [capability(t, context_of.get(n), examples) for n, t in tools.items()]
        if self.options["skills"]:
            caps += skill_capabilities(examples)
        self.tools = dict(tools)
        self.schemas = {n: schema_of(t) for n, t in tools.items()}
        missing = [c for c in caps if not c.examples and c.kind == "tool"]
        logger.info("tool search | indexing={} missing_examples={}", len(caps), len(missing))
        # Built in a thread (vectors cached on disk, so later starts are quick); the index in
        # use stays until the new one is ready.
        if self._embedder is None and self._embedder_factory is None:
            return  # the model failed: every tool stays published
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._dense is not None and not self._dense.done():
            self._dense.cancel()
        self._dense = loop.create_task(self._densify(caps, key))

    def _build(self, caps, embedder, vectors=None) -> CapabilityIndex:
        preset = self.options["ranking"]
        graph = ToolGraph.build(caps, follows=FOLLOWS)
        expand = graph.expand
        graph.expand = lambda r: expand(r, seeds=int(preset["seeds"]), spread=preset["spread"])
        index = CapabilityIndex(
            caps,
            embedder=embedder,
            graph=graph if preset["spread"] else None,
            weights=[preset["lexical_weight"], 1.0],
            vectors=vectors,
        )
        if index.gate is not None:
            index.gate.boost, index.gate.penalty = preset["boost"], preset["penalty"]
        return index

    async def _densify(self, caps, key) -> None:
        try:
            if self._embedder is None:
                self._embedder = await asyncio.to_thread(self._embedder_factory)
            cache = VECTORS_DIR / f"{self.options['embeddings_id']}.json"
            vectors = _load(cache)
            index = await asyncio.to_thread(self._build, caps, self._embedder, vectors)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - no model: every tool stays published
            logger.warning("tool search | model unavailable, every tool published: {}", exc)
            self._embedder_factory = None
            return
        if index.dense is not None and len(index.dense.cache) != len(vectors):
            fresh = {t: [round(float(x), 5) for x in v] for t, v in index.dense.cache.items()}
            try:
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(json.dumps(fresh), "utf-8")
            except OSError as exc:
                logger.info("tool search | vector cache not saved: {}", exc)
        if self._key == key:  # still the same catalog
            first = self.index is None
            self.index = index
            self._cache.clear()
            logger.info("tool search | index ready ({} vectors)", len(index.dense.cache))
            if first and self.on_ready is not None:
                self.on_ready()

    @staticmethod
    def _skills_stamp() -> tuple:
        try:
            return tuple(
                sorted((str(p), p.stat().st_mtime) for p in paths.SKILLS_DIR.rglob("SKILL.md"))
            )
        except OSError:
            return ()

    def search(self, query: str, active, k: int | None = None) -> list[Capability]:
        if self.index is None or not query.strip():
            return []
        state = {STATE_KEYS[c]: 1 for c in active if c in STATE_KEYS}
        k = min(k or self.options["top_k"], self.options["top_k"])
        key = (query, frozenset(state), k)
        if key not in self._cache:
            self._cache[key] = [h.capability for h in self.index.search(query, state, k)]
            if len(self._cache) > 256:
                self._cache.pop(next(iter(self._cache)))
        return self._cache[key]

    def block(self, query: str, active, k: int | None = None) -> str:
        hits = self.search(query, active, k)
        return render(hits, self.schemas, self.guidance) if hits else ""

    async def block_async(self, query: str, active, k: int | None = None) -> str:
        """`block`, off the event loop: the query needs an embedding (~3 ms with e5-small)."""
        if self.index is None:
            return ""
        return await asyncio.to_thread(self.block, query, active, k)

    # ── example generation (once per tool, with the voice model) ──────────────────────

    def learn(self, llm) -> None:
        """Ask `llm` once for example requests of the tools that have none (MCP servers the
        user adds); saved in storage/tool_examples.json and indexed on the next refresh."""
        if not self.options["learn_examples"] or self.index is None or llm is None:
            return
        if self._learning is not None and not self._learning.done():
            return
        missing = [c for c in self.index.caps.values() if not c.examples and c.kind == "tool"]
        if missing:
            self._learning = asyncio.create_task(self._learn(llm, missing[:40]))

    async def _learn(self, llm, caps: list[Capability]) -> None:
        from livekit.agents.llm import ChatContext

        from eurus.adapters.livekit.llm_text import complete

        text = "\n".join(f"- {c.signature(240)}" for c in caps)
        ctx = ChatContext.empty()
        ctx.add_message(role="user", content=EXAMPLES_PROMPT.format(tools=text))
        try:
            raw = await complete(llm, ctx)
            data = json.loads(re.search(r"\{.*\}", raw, re.S).group(0))  # type: ignore[union-attr]
        except Exception as exc:  # noqa: BLE001 - best effort, retried on the next refresh
            logger.info("tool search | example generation failed: {}", exc)
            return
        known = {c.name for c in caps}
        learned = _load(LEARNED_PATH)
        for name, meta in data.items():
            if name in known and isinstance(meta, dict):
                learned[name] = {
                    "examples": [str(e) for e in meta.get("examples", [])][:6],
                    "keywords": [str(k) for k in meta.get("keywords", [])][:8],
                }
        LEARNED_PATH.parent.mkdir(parents=True, exist_ok=True)
        LEARNED_PATH.write_text(json.dumps(learned, ensure_ascii=False, indent=1), "utf-8")
        self._key = None  # the next refresh indexes them
        logger.info("tool search | learned examples for {} tools", len(data))

    # ── meta tools ────────────────────────────────────────────────────────────────────

    async def call(
        self, name: str, arguments: Any, session=None, bind=None, published: Mapping = {}
    ) -> str:
        """Run a discoverable tool as the model would; errors come back as JSON. `published`:
        the tools published directly, reachable too: one published mid-turn (a loaded skill's)
        is not yet in the model's list for the rest of that turn."""
        import jsonschema

        from eurus.adapters.livekit.tool_server import invoke_tool

        if name.startswith("skill:"):
            name, arguments = "skill_view", {"skill_name": name.split(":", 1)[1]}
        tool = self.tools.get(name) or published.get(name)
        if tool is None:
            return json.dumps({"ok": False, "code": "unknown_tool", "detail": name})
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments or "{}")
            except ValueError as exc:
                return json.dumps({"ok": False, "code": "invalid_arguments", "detail": str(exc)})
        arguments = arguments or {}
        try:
            schema = self.schemas.get(name) or schema_of(tool)
            jsonschema.validate(arguments, schema["parameters"])
        except jsonschema.ValidationError as exc:
            return json.dumps({"ok": False, "code": "invalid_arguments", "detail": exc.message})
        logger.info("tool search | tool_call {}", name)
        from eurus.tools.recall_tool import TOOL_LIMIT, TOOL_PREVIEW, offload

        output = await invoke_tool(tool, name, arguments, session, bind)
        # A skill's body is its instructions: skill_view sizes it itself, never a 300-char preview.
        # Nor a live list: it goes whole, and its old answers go to the index (index_told).
        if name == "skill_view" or live_list(name, arguments):
            return output
        return offload(output, limit=TOOL_LIMIT, preview=TOOL_PREVIEW)

    async def find(self, query: str, active, k: int | None = None) -> str:
        """The `k` best matches (at most `top_k`) for the model's own words; a short list,
        so never offloaded."""
        return await self.block_async(query, active, k) or "no matching tool"
