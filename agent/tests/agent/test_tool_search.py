"""Tool search in the agent: what is published, what is found per request, `tool_call`."""

import json
import re

import pytest
from livekit.agents import function_tool, llm

from eurus.agent import prompts
from eurus.agent.agent import LIVE_TAG, EurusVoiceAgent
from eurus.agent.tool_search import (
    ATTACHED,
    BLOCK_TAG,
    NOTICE,
    STALE_LIMIT,
    STALE_NOTE,
    STILL_RUNNING,
    index_told,
    indexed,
    render,
    strip_old_tool_calls,
    unwrap,
    with_running_calls,
)
from eurus.config.settings import ConfigurationError, tool_search_options


class FakeEmbedder:
    """Two dimensions: terminal-ish and anything else."""

    def embed(self, texts):
        return [(1.0, 0.0) if "terminal" in t.lower() else (0.0, 1.0) for t in texts]


@pytest.fixture(autouse=True)
def _no_vector_cache(tmp_path, monkeypatch):
    from eurus.agent import tool_search

    monkeypatch.setattr(tool_search, "VECTORS_DIR", tmp_path)


def _agent(**options):
    return EurusVoiceAgent(
        tool_search=tool_search_options({"enabled": True, **options}),
        embedder_factory=FakeEmbedder,
    )


async def _ready(agent):
    """First rebuild, the index built in the background, and the rebuild it triggers."""
    await agent.rebuild()
    await agent.search._dense
    await agent._ready_task
    return agent


def _names(agent):
    return {t.id for t in agent.tools}


def test_options_validate_and_fill_defaults():
    options = tool_search_options({"top_k": 5, "ranking": {"spread": 0.5}})
    assert options["top_k"] == 5 and options["ranking"]["spread"] == 0.5
    assert options["ranking"]["seeds"] == 2 and not options["enabled"]
    for bad in ({"top_k": 0}, {"nope": 1}, {"ranking": {"spread": -1}}, {"core": "x"}):
        with pytest.raises(ConfigurationError):
            tool_search_options(bad)


@pytest.mark.asyncio
async def test_off_changes_nothing():
    agent = EurusVoiceAgent()
    await agent.rebuild()
    assert not _names(agent) & {"tool_call", "tool_find", "tool_load"}
    assert "skills_list" in _names(agent)


@pytest.mark.asyncio
async def test_on_publishes_core_and_meta_tools_and_indexes_the_rest():
    agent = await _ready(_agent(core=["get_time", "memory"]))
    assert _names(agent) == {"get_time", "memory", "state", "tool_call", "tool_find", "tool_load"}
    reachable = agent.published()
    assert "skills_list" in reachable and "terminal" in reachable
    assert "skill_manage" not in reachable  # `admin` is locked until it is active
    assert "skills_list" in agent.search.tools


@pytest.mark.asyncio
async def test_an_active_context_publishes_its_tools_directly():
    agent = _agent(core=["get_time"])
    agent.registry.activate({"admin"}, "test")
    await _ready(agent)
    assert "skill_manage" in _names(agent)


@pytest.mark.asyncio
async def test_prompt_drops_the_skills_index_and_adds_the_guidance(monkeypatch):
    monkeypatch.setattr(prompts, "build_skills_index", lambda: "  x:\n    - demo: Demo")
    on = prompts.build_instructions(tool_names={"skill_view"}, tool_search=True)
    off = prompts.build_instructions(tool_names={"skill_view"})
    assert "<available_skills>" in off and "<available_skills>" not in on
    assert "tool_call(name, arguments)" in on


@pytest.mark.asyncio
async def test_tool_find_returns_the_matches_and_nothing_is_added_unasked():
    agent = await _ready(_agent(core=["get_time"]))
    out = await agent.tool_find(None, "qué terminales tengo abiertas")
    assert f"<{BLOCK_TAG}>" in out and "terminal_manage" in out
    assert not hasattr(agent, "_with_found_tools")  # a "hola" carries no tool list


def test_old_tool_calls_leave_the_request_but_the_current_turn_keeps_its_own():
    ctx = llm.ChatContext.empty()
    ctx.add_message(role="user", content="uno")
    ctx.items.append(llm.FunctionCall(call_id="a", name="x", arguments="{}"))
    ctx.items.append(llm.FunctionCallOutput(call_id="a", name="x", output="r", is_error=False))
    ctx.add_message(role="assistant", content="hecho")
    ctx.add_message(role="user", content="dos")
    ctx.items.append(llm.FunctionCall(call_id="b", name="y", arguments="{}"))
    out = strip_old_tool_calls(ctx)
    kinds = [(i.type, getattr(i, "call_id", None)) for i in out.items]
    assert ("function_call", "a") not in kinds and ("function_call_output", "a") not in kinds
    assert ("function_call", "b") in kinds
    assert len(ctx.items) == 6  # the original is untouched


def _opened(ctx, call_id):
    ctx.items.append(llm.FunctionCall(call_id=call_id, name="acp_create_session", arguments="{}"))


def _open_result(ctx, call_id):
    ctx.items.append(
        llm.FunctionCallOutput(
            call_id=call_id, name="acp_create_session", output="s1", is_error=False
        )
    )


def test_a_call_from_an_interrupted_reply_stays_until_eurus_speaks():
    ctx = llm.ChatContext.empty()
    ctx.add_message(role="user", content="abre una sesión en MiTurno")
    _opened(ctx, "a")
    ctx.add_message(role="user", content="con la landing")
    _open_result(ctx, "a")
    ctx.add_message(role="user", content="y que evalúe el SEO")
    kinds = [(i.type, getattr(i, "call_id", None)) for i in strip_old_tool_calls(ctx).items]
    assert ("function_call", "a") in kinds and ("function_call_output", "a") in kinds
    ctx.add_message(role="assistant", content="Ya está en ello.")
    ctx.add_message(role="user", content="gracias")
    assert all(i.type == "message" for i in strip_old_tool_calls(ctx).items)


def test_a_call_still_running_is_shown_before_the_users_last_message():
    ctx = llm.ChatContext.empty()
    ctx.add_message(role="user", content="abre una sesión en MiTurno")
    ctx.add_message(role="user", content="con la landing")
    assert with_running_calls(ctx, []) is ctx
    out = with_running_calls(ctx, [("acp_create_session", {"cwd": "/m"})]).items
    assert [i.type for i in out] == ["message", "function_call", "function_call_output", "message"]
    assert out[2].output == STILL_RUNNING and out[3].text_content == "con la landing"
    assert len(ctx.items) == 2


def test_an_attached_image_starts_no_turn_and_keeps_the_call_that_returned_it():
    ctx = llm.ChatContext.empty()
    ctx.add_message(role="user", content="haz clic en Technology")
    ctx.items.append(llm.FunctionCall(call_id="w", name="get_window_state", arguments="{}"))
    ctx.items.append(
        llm.FunctionCallOutput(call_id="w", name="get_window_state", output="[454]", is_error=False)
    )
    ctx.add_message(role="user", content=["Here is the image."], extra={ATTACHED: True})
    kinds = [(i.type, getattr(i, "call_id", None)) for i in strip_old_tool_calls(ctx).items]
    assert ("function_call_output", "w") in kinds  # the elements stay for the next step


@pytest.mark.asyncio
async def test_tool_call_runs_a_found_tool_and_validates_arguments():
    agent = await _ready(_agent(core=["get_time"]))
    out = await agent.search.call("skills_list", {})
    assert "unknown_tool" not in out
    bad = json.loads(await agent.search.call("terminal_read", {"lines": "x"}))
    assert bad["code"] == "invalid_arguments"
    assert json.loads(await agent.search.call("nope", {}))["code"] == "unknown_tool"


def test_render_marks_optional_arguments_and_enums():
    from eurus.application.capability_index import Capability

    cap = Capability("client_window_show", "Open an app window.")
    schema = {
        "client_window_show": {
            "parameters": {
                "properties": {
                    "windowId": {"type": "string", "enum": ["flows", "settings"]},
                    "focus": {"type": "boolean"},
                },
                "required": ["windowId"],
            }
        }
    }
    text = render([cap], schema)
    assert "client_window_show(windowId: flows|settings, focus?: boolean)" in text


@pytest.mark.asyncio
async def test_settings_switch_it_on_and_off_live_and_keep_the_loaded_model():
    agent = EurusVoiceAgent()
    await agent.rebuild()
    assert "tool_call" not in _names(agent)
    on = tool_search_options({"enabled": True, "core": ["get_time"]})
    await agent.configure_tool_search(on, FakeEmbedder)
    await agent.search._dense
    await agent._ready_task
    assert _names(agent) == {"get_time", "state", "tool_call", "tool_find", "tool_load"}
    model = agent.search._embedder
    await agent.configure_tool_search(tool_search_options({"enabled": True, "top_k": 3}))
    assert agent.search._embedder is model and agent.search.options["top_k"] == 3
    await agent.configure_tool_search(tool_search_options({}))
    assert "tool_call" not in _names(agent) and "skills_list" in _names(agent)


def test_context_rules_see_the_tool_a_tool_call_ran():
    agent = _agent()
    call = {"name": "acp_load_session", "arguments": {"sessionId": "s1"}}
    name, arguments = unwrap("tool_call", call)
    assert agent.registry.evaluate(name, arguments, '{"ok": true}', False)
    assert "code" in agent.registry.active  # as if the model had called it directly
    assert unwrap("tool_call", {"name": "skill:demo"}) == ("skill_view", {"skill_name": "demo"})
    assert unwrap("tool_call", {"name": 3}) == ("tool_call", {"name": 3})
    assert unwrap("get_time", {}) == ("get_time", {})


@pytest.mark.asyncio
async def test_the_client_list_says_which_tools_are_direct_and_a_new_core_is_announced():
    from eurus.application.events import EventBus, EventContext

    agent = _agent(core=["get_time"])
    bus = EventBus("s")
    agent.event_context = lambda: EventContext(bus, 0)
    events = bus.subscribe()
    await _ready(agent)
    payload = [e for e in _drain(events) if e.type == "TOOL_CONTEXT"][-1].payload
    tools = {t["name"]: t for t in payload["tools"]}
    assert payload["search"] and tools["get_time"]["direct"] and not tools["skills_list"]["direct"]
    # «directa» on a tool (toolSet with `direct`): a new core through the live applier
    on = tool_search_options({"enabled": True, "core": ["get_time", "skills_list"]})
    await agent.configure_tool_search(on, FakeEmbedder)
    await agent.search._dense
    await agent._ready_task
    payload = [e for e in _drain(events) if e.type == "TOOL_CONTEXT"][-1].payload
    assert {t["name"] for t in payload["tools"] if t["direct"]} == {"get_time", "skills_list"}
    assert "skills_list" in _names(agent)


def _drain(subscription):
    out = []
    while not subscription.queue.empty():
        out.append(subscription.queue.get_nowait())
    return out


@pytest.mark.asyncio
async def test_a_loaded_skill_publishes_its_tools_until_the_reset(monkeypatch, tmp_path):
    from unittest.mock import Mock

    from eurus.application.state import ConversationState
    from eurus.tools import skills_tool

    monkeypatch.setattr(skills_tool, "SKILLS_DIR", tmp_path / "skills")
    folder = tmp_path / "skills" / "demo"
    folder.mkdir(parents=True)
    head = "---\nname: demo\ndescription: d\n"
    (folder / "SKILL.md").write_text(head + "tools: [web_*, terminal]\n---\n# B\n", "utf-8")
    agent = await _ready(_agent(core=["get_time"]))
    agent.conversation = ConversationState()
    assert not _names(agent) & {"web_search", "terminal"}
    context = Mock()
    context.session.current_agent = agent
    view = await skills_tool.skill_view(context, "demo")
    assert view.startswith("Tools loaded for this skill: terminal, web_search.")
    assert {"web_search", "terminal"} <= _names(agent)
    assert agent.conversation.continue_requested  # the reply goes on in a turn that sees them
    # same turn: the model's list is still the old one, so tool_call must reach them
    out = await agent.search.call("terminal", {"bad": 1}, published=agent.published())
    assert '"code": "invalid_arguments"' in out  # found and validated, not unknown_tool
    assert "unknown_tool" in await agent.search.call("terminal", {})
    # the model decides the task is over: the tools leave and stay findable
    out = await agent.tool_load(None, ["skill:demo"], unload=True)
    assert out == "unloaded: terminal, web_search"
    assert not _names(agent) & {"web_search", "terminal"} and "terminal" in agent.published()
    assert await agent.tool_load(None, ["skill:demo"], unload=True) == "nothing loaded matches"
    await skills_tool.skill_view(context, "demo")
    agent.registry.reset()  # a new conversation: the skill's context goes, nothing stays hidden
    await agent.rebuild()
    assert not _names(agent) & {"web_search", "terminal"}
    assert "skill:demo" not in agent.registry.contexts and "terminal" in agent.published()
    (folder / "SKILL.md").write_text(head + "---\n# B\n", "utf-8")  # no `tools:`
    assert "Tools loaded" not in await skills_tool.skill_view(context, "demo")


@pytest.mark.asyncio
async def test_tool_load_publishes_found_tools_until_unloaded():
    from eurus.application.state import ConversationState

    agent = await _ready(_agent(core=["get_time"]))
    agent.conversation = ConversationState()
    assert "tool_load" in _names(agent) and "terminal" not in _names(agent)
    out = await agent.tool_load(None, ["terminal", "web_*"])
    assert out.startswith("loaded: terminal, web_search.")
    assert {"terminal", "web_search"} <= _names(agent)
    assert agent.conversation.continue_requested  # goes on in a turn that sees them
    assert "skill_manage" not in await agent.tool_load(None, ["skill_manage"])  # admin: locked
    assert await agent.tool_load(None, ["web_*"], unload=True) == "unloaded: web_search"
    assert "terminal" in _names(agent) and "web_search" not in _names(agent)
    agent.registry.reset()
    await agent.rebuild()
    assert "terminal" not in _names(agent) and "terminal" in agent.published()


@pytest.mark.asyncio
async def test_tool_find_returns_at_least_five_and_more_when_asked():
    agent = await _ready(_agent(core=["get_time"]))

    def hits(out):
        return re.findall(r"^- [\w:.-]+\(", out, re.M)  # tool lines, not their guidance

    assert len(hits(await agent.tool_find(None, "abrir una terminal", count=1))) == 5
    assert len(hits(await agent.tool_find(None, "abrir una terminal", count=7))) == 7


def _query(ctx, call_id, args, out, name="task"):
    ctx.items.append(llm.FunctionCall(call_id=call_id, name=name, arguments=json.dumps(args)))
    ctx.items.append(
        llm.FunctionCallOutput(call_id=call_id, name=name, output=json.dumps(out), is_error=False)
    )


def _outputs(ctx):
    items = index_told(ctx).items
    return {i.call_id: i.output for i in items if i.type == "function_call_output"}


def test_only_latest_list_stays_in_the_request():
    big = {"ok": True, "tasks": ["x" * (STALE_LIMIT // 2)]}
    ctx = llm.ChatContext.empty()
    _query(ctx, "a", {"action": "list"}, big)
    _query(ctx, "show", {"action": "show", "ref": "demo/x"}, big)
    _query(ctx, "sessions", {"action": "list"}, big, name="acp_session")
    _query(ctx, "b", {"action": "list", "project": "demo"}, big)
    assert index_told(ctx) is ctx  # one out of date: below the batch
    _query(ctx, "c", {"name": "task", "arguments": {"action": "list"}}, big, name="tool_call")
    out = _outputs(ctx)
    assert out["a"].startswith("Lista de tareas consultada a las ")
    assert out["a"].endswith(STALE_NOTE) and out["b"].endswith(STALE_NOTE)
    assert all(json.loads(out[k]) == big for k in ("show", "sessions", "c"))
    assert STALE_NOTE not in str(ctx.items)  # the original is untouched
    _query(ctx, "d", {"action": "list"}, big)
    again = _outputs(ctx)
    assert again["a"] == out["a"] and json.loads(again["c"]) == big  # waits for its batch


def test_a_failed_query_does_not_expire_the_list_before():
    big = {"ok": True, "tasks": ["x" * STALE_LIMIT]}
    ctx = llm.ChatContext.empty()
    _query(ctx, "a", {"action": "list"}, big)
    _query(ctx, "b", {"action": "list", "project": "z"}, {"ok": False, "code": "unknown_project"})
    assert index_told(ctx) is ctx


@pytest.mark.asyncio
async def test_a_live_list_run_with_tool_call_is_never_cut():
    whole = json.dumps({"tasks": ["x" * 9000]})

    async def task(raw_arguments: dict) -> str:
        return whole

    schema = {"name": "task", "description": "d", "parameters": {"type": "object"}}
    agent = await _ready(_agent(core=["get_time"]))
    agent.search.tools["task"] = function_tool(task, raw_schema=schema)
    assert await agent.search.call("task", {"action": "list"}) == whole
    assert len(await agent.search.call("task", {"action": "add"})) < 4000


BIG = "resultado " * (STALE_LIMIT // 10)


def _told(call_id="a", *, turns=2, interrupted=False, message="corto"):
    """A result, Eurus' reply about it and the user turns that followed."""
    ctx = llm.ChatContext.empty()
    ctx.add_message(role="user", content="¿cómo va x?")
    _query(ctx, call_id, {"action": "show", "ref": "demo/x", "text": message}, BIG)
    ctx.add_message(role="assistant", content="Va bien.", interrupted=interrupted)
    for n in range(turns):
        ctx.add_message(role="user", content=f"otra cosa {n}")
    return ctx


def test_told_result_becomes_index():
    ctx = _told(message="encargo largo " * 60)
    out = index_told(ctx)
    [line] = [i.output for i in out.items if i.type == "function_call_output"]
    assert re.fullmatch(r"\d\d:\d\d · task show demo/x · ya dicho · ref h\d+", line)
    [call] = [i for i in out.items if i.type == "function_call"]
    args = json.loads(call.arguments)  # still valid arguments, the long one cut with its ref
    assert args["ref"] == "demo/x" and len(args["text"]) < 200 and "[ref h" in args["text"]
    said = [i.text_content for i in out.items if i.type == "message"]
    assert said == ["¿cómo va x?", "Va bien.", "otra cosa 0", "otra cosa 1"]
    assert BIG in str(ctx.items)  # the history itself is untouched
    ctx.add_message(role="user", content="y otra")
    again = [i.output for i in index_told(ctx).items if i.type == "function_call_output"]
    assert again == [line]  # the same in every later request: the cache holds


def test_untold_result_stays_whole():
    def whole(ctx, **kw):
        return index_told(ctx, **kw) is ctx

    assert whole(_told(turns=1))  # they may still be asking about it
    assert whole(_told(interrupted=True, turns=4))
    assert whole(_told(), more=False)  # mid-turn: no new batch
    silent = _told(turns=3)
    silent.items[:] = [i for i in silent.items if getattr(i, "role", "") != "assistant"]
    assert whole(silent)
    notices = _told(turns=1)  # what Eurus adds with the user's role is not a user turn
    notices.add_message(role="user", content="aviso", extra={NOTICE: {"told": False}})
    notices.add_message(role="user", content="foto", extra={ATTACHED: True})
    assert whole(notices)
    small = _told()
    small.items[2].output = "x" * 5000  # told, but below the batch
    assert whole(small)
    skill = _told()
    skill.items[1].name = "skill_view"  # the procedure it is following
    assert whole(skill)


class _Brain:
    """A direct model: it keeps no history of its own."""


@pytest.mark.asyncio
async def test_one_live_state_per_request_current_and_never_stored(monkeypatch):
    from types import SimpleNamespace

    from livekit.agents import Agent

    sent = []

    async def node(agent, chat_ctx, tools, model_settings):
        sent.append(chat_ctx)
        yield "vale"

    monkeypatch.setattr(Agent.default, "llm_node", node)
    monkeypatch.setattr("eurus.agent.agent.dataset.record", lambda *a, **k: None)
    agent = EurusVoiceAgent()
    monkeypatch.setattr(agent, "_voice_llm", lambda: _Brain())
    now = ["- assistant: working"]
    agent.acp = SimpleNamespace(live_state=lambda: now[0])
    ctx = llm.ChatContext.empty()

    async def turn(text):
        ctx.add_message(role="user", content=text)
        [c async for c in agent.llm_node(ctx, [], None)]
        return [i.text_content for i in sent[-1].items if LIVE_TAG in (i.text_content or "")]

    assert await turn("hola") == [f"{LIVE_TAG}\n- assistant: working"]
    now[0] = "- assistant: idle"
    assert await turn("¿y ahora?") == [f"{LIVE_TAG}\n- assistant: idle"]  # one, the current
    assert LIVE_TAG not in str(ctx.items)
    now[0] = ""
    assert await turn("nada abierto") == []


@pytest.mark.asyncio
async def test_an_acp_brain_gets_no_state_nor_new_batches_in_a_turn_only_when_quiet(monkeypatch):
    from types import SimpleNamespace

    from livekit.agents import Agent

    sent, renewed = [], []

    async def node(agent, chat_ctx, tools, model_settings):
        sent.append(chat_ctx)
        yield "vale"

    async def renew(items):
        renewed.append(indexed(items))

    monkeypatch.setattr(Agent.default, "llm_node", node)
    monkeypatch.setattr("eurus.agent.agent.dataset.record", lambda *a, **k: None)
    brain = SimpleNamespace(renew=renew, idle=False)
    ctx = _told()
    agent = EurusVoiceAgent()
    agent._chat_ctx = ctx
    monkeypatch.setattr(agent, "_voice_llm", lambda: brain)
    agent.acp = SimpleNamespace(live_state=lambda: "- assistant: working")
    [c async for c in agent.llm_node(ctx, [], None)]
    assert LIVE_TAG not in str(sent[-1].items) and BIG in str(sent[-1].items)
    await agent.tidy()
    assert renewed == []  # the brain is in a turn
    brain.idle = True
    await agent.tidy()
    assert renewed == [{i.id for i in ctx.items if i.type == "function_call_output"}]
