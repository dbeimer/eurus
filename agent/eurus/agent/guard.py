"""Watches what the model is reading when it decides to act (docs/outside-content.md).

Every request goes through `Guard.watch`: results other people wrote are marked as data, and what
the request holds of them decides which calls wait for the user's yes. Asking is
`ActionApprovals`' work; here it is only decided when."""

from __future__ import annotations

import functools
import inspect
import json
import re
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING

from livekit.agents import RunContext
from livekit.agents.llm import FunctionTool, RawFunctionTool, ToolError

from eurus.agent.tool_search import indexed, unwrap, user_spoke
from eurus.application import outside
from eurus.config.settings import TRUSTED_COMMANDS
from eurus.tools.skills_tool import user_turns

if TYPE_CHECKING:
    from eurus.adapters.livekit.action_approval import ActionApprovals

MAC = "tu Mac"
AGAIN = "Approved: call the same tool again now with exactly the same input. It goes through once."
_REF = re.compile(r"\bref ([rh]\d+)\b")
_APPROVAL = re.compile(r"request_id (\w+)")
_outside_refs: set[str] = set()
_approvals_bring: dict[str, bool] = {}


@dataclass(frozen=True)
class Sight:
    """What the model is reading of others: `fresh` if it came after the user's last words."""

    sources: tuple[str, ...] = ()
    fresh: bool = False


_side_sight: ContextVar[Sight | None] = ContextVar("eurus_side_sight", default=None)


def _arguments(raw: str | None) -> dict:
    try:
        args = json.loads(raw or "{}")
    except ValueError:
        return {}
    return args if isinstance(args, dict) else {}


def _asked(text: str) -> str | None:
    """The approval this result asks for, if Eurus and not a tool wrote it."""
    from eurus.adapters.livekit.action_approval import NEEDS_APPROVAL

    found = _APPROVAL.search(text)
    return found[1] if found and text == NEEDS_APPROVAL.format(id=found[1]) else None


def _own_words(text: str) -> bool:
    from eurus.adapters.livekit import action_approval as A
    from eurus.adapters.livekit.acp_rpc import ONLY_THE_USER
    from eurus.adapters.mcp.manager import NO_APPROVER

    asking = (NO_APPROVER, ONLY_THE_USER, A.NOT_CLEAR, A.NOT_READ)
    return text in (*asking, AGAIN, A.ANSWERED, A.REJECTED)


def _source(call, output) -> str | None:
    """The tool that brought this result, if somebody else may have written it."""
    name, args = unwrap(call.name, _arguments(call.arguments))
    if name == "recall":
        brought = args.get("ref") in _outside_refs
    elif name == "permission_choose":
        latest = next(reversed(_approvals_bring), None)
        brought = _approvals_bring.get(args.get("request_id") or latest, False)
    elif name in ("script_run", "skill_run"):
        brought = output.output.startswith("exit code:")
    else:
        brought = outside.brings(name, args)
    if asked := _asked(output.output):
        _approvals_bring[asked] = brought
        return None
    return name if brought and not _own_words(output.output) else None


def look(chat_ctx, spoke=user_spoke):
    """`chat_ctx` with what others wrote marked as such, and what it holds of them."""
    items, told = chat_ctx.items, indexed(chat_ctx.items)
    calls = {i.call_id: i for i in items if i.type == "function_call"}
    brought = {}
    for i, item in enumerate(items):
        if item.type == "function_call_output" and (call := calls.get(item.call_id)):
            if source := _source(call, item):
                _outside_refs.update(_REF.findall(item.output))
                if item.id not in told:
                    brought[i] = source
    if not brought:
        return chat_ctx, Sight()
    last = max((i for i, item in enumerate(items) if spoke(item)), default=-1)
    chat_ctx = chat_ctx.copy()
    for i, source in brought.items():
        item = chat_ctx.items[i]
        chat_ctx.items[i] = item.model_copy(update={"output": outside.mark(item.output, source)})
    return chat_ctx, Sight(tuple(dict.fromkeys(brought.values())), max(brought) > last)


def look_aside(chat_ctx):
    """`look` for a side conversation: its calls, made in this same task, go by it."""
    chat_ctx, sight = look(chat_ctx)
    _side_sight.set(sight)
    return chat_ctx


class Guard:
    def __init__(self) -> None:
        self.approvals: ActionApprovals | None = None
        self.trusted_commands: list[str] = TRUSTED_COMMANDS
        self._voice_sight = Sight()
        self._agent_reading: tuple[str, int] | None = None
        self._open_site: str | None = None
        self._clicks_granted: tuple[str | None, int] | None = None
        self._approved_once: set[str] = set()
        self._watched: dict[int, tuple] = {}

    def watch(self, chat_ctx, spoke=user_spoke):
        chat_ctx, self._voice_sight = look(chat_ctx, spoke)
        return chat_ctx

    def agent_read(self, source: str) -> None:
        self._agent_reading = source, user_turns()

    def forget_reading(self) -> None:
        self._agent_reading = None

    @property
    def sight(self) -> Sight:
        side = _side_sight.get()
        if side is not None or self._agent_reading is None:
            return side or self._voice_sight
        source, turn = self._agent_reading
        fresh = self._voice_sight.fresh or turn == user_turns()
        return Sight((*self._voice_sight.sources, source), fresh)

    def waits(self, name: str, args: dict) -> bool:
        sight = self.sight
        if not sight.sources:
            return False
        enough = outside.CHANGE if sight.fresh else outside.DANGER
        if outside.risk(name, args, self.trusted_commands) < enough:
            return False
        here = outside.clicks(str(args.get("command") or ""))
        return not (here and self._clicks_granted == (self._open_site, user_turns()))

    def _runs(self, name: str, args: dict) -> None:
        if name in ("terminal", "terminal_open"):
            self._open_site = outside.site(str(args.get("command") or "")) or self._open_site

    async def _hold(self, name: str, args: dict, run, server: str = MAC) -> str:
        if self.approvals is None:
            from eurus.adapters.mcp.manager import NO_APPROVER

            return NO_APPROVER
        question = (
            f"Eurus quiere usar {name} en {server}\n"
            f"Lo pide después de leer contenido ajeno ({', '.join(self.sight.sources)})."
        )
        return await self.approvals.hold(question, args, run)

    def watched(self, tool):
        """The same tool, asking first when what was read could be behind the call."""
        if not isinstance(tool, FunctionTool | RawFunctionTool) or not outside.may_harm(tool.id):
            return tool
        if id(tool) not in self._watched:
            self._watched[id(tool)] = (tool, self._wrap(tool))
        return self._watched[id(tool)][1]

    def _wrap(self, tool):
        name, signature = tool.id, inspect.signature(tool)

        @functools.wraps(tool)
        async def invoke(*args, **kwargs):
            bound = signature.bind(*args, **kwargs)
            given = {
                k: v
                for k, v in bound.arguments.items()
                if not isinstance(v, RunContext) and v != signature.parameters[k].default
            }
            given = given.get("raw_arguments", given)
            if not self.waits(name, given):
                self._runs(name, given)
                return await tool(*args, **kwargs)

            async def run():
                if outside.clicks(str(given.get("command") or "")):
                    self._clicks_granted = self._open_site, user_turns()
                self._runs(name, given)
                return await tool(*bound.args, **bound.kwargs)

            server = getattr(tool, "mcp_server", None) or MAC
            raise ToolError(await self._hold(name, given, run, server))

        watched = type(tool)(invoke, tool.info)
        watched.__signature__ = signature
        return watched

    async def allows(self, tool: str, kind: str, args: dict) -> bool:
        """Whether an ACP brain may use one of its own tools now; if not, the user is asked."""
        name, given = outside.native(tool, kind, args)
        key = json.dumps([name, given], sort_keys=True, ensure_ascii=False)
        if key in self._approved_once:
            self._approved_once.discard(key)
        elif self.waits(name, given):

            async def run():
                self._approved_once.add(key)
                return AGAIN

            text = await self._hold(name, given, run)
            if self.approvals is not None:
                await self.approvals.announce(text)
            return False
        self._runs(name, given)
        return True
