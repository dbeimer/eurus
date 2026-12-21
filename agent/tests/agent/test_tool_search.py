"""Tool search in the agent: what is published, what is found per request, `tool_call`."""

import json

import pytest
from livekit.agents import llm

from eurus.agent import prompts
from eurus.agent.agent import EurusVoiceAgent
from eurus.agent.tool_search import BLOCK_TAG, render, strip_old_tool_calls, unwrap
from eurus.config.settings import ConfigurationError, tool_search_options


def _agent(**options):
    return EurusVoiceAgent(tool_search=tool_search_options({"enabled": True, **options}))


def _names(agent):
    return {t.id for t in agent.tools}


def test_options_validate_and_fill_defaults():
    options = tool_search_options({"top_k": 5, "ranking": {"spread": 0.25}})
    assert options["top_k"] == 5 and options["ranking"]["spread"] == 0.25
    assert options["ranking"]["seeds"] == 2 and not options["enabled"]
    for bad in ({"top_k": 0}, {"nope": 1}, {"ranking": {"spread": -1}}, {"core": "x"}):
        with pytest.raises(ConfigurationError):
            tool_search_options(bad)


@pytest.mark.asyncio
async def test_off_changes_nothing():
    agent = EurusVoiceAgent()
    await agent.rebuild()
    assert not _names(agent) & {"tool_call", "tool_find"}
    assert "skills_list" in _names(agent)


@pytest.mark.asyncio
async def test_on_publishes_core_and_meta_tools_and_indexes_the_rest():
    agent = _agent(core=["get_time", "memory"])
    await agent.rebuild()
    assert _names(agent) == {"get_time", "memory", "tool_call", "tool_find"}
    reachable = agent.published()
    assert "skills_list" in reachable and "terminal" in reachable
    assert "skill_manage" not in reachable  # `admin` is locked until it is active
    assert "skills_list" in agent.search.tools


@pytest.mark.asyncio
async def test_an_active_context_publishes_its_tools_directly():
    agent = _agent(core=["get_time"])
    agent.registry.activate({"admin"}, "test")
    await agent.rebuild()
    assert "skill_manage" in _names(agent)


@pytest.mark.asyncio
async def test_prompt_drops_the_skills_index_and_adds_the_guidance(monkeypatch):
    monkeypatch.setattr(prompts, "build_skills_index", lambda: "  x:\n    - demo: Demo")
    on = prompts.build_instructions(tool_names={"skill_view"}, tool_search=True)
    off = prompts.build_instructions(tool_names={"skill_view"})
    assert "<available_skills>" in off and "<available_skills>" not in on
    assert "tool_call(name, arguments)" in on


@pytest.mark.asyncio
async def test_each_llm_call_gets_the_found_tools_without_touching_the_history():
    agent = _agent(core=["get_time"])
    await agent.rebuild()
    ctx = llm.ChatContext.empty()
    ctx.add_message(role="user", content="qué terminales tengo abiertas")
    out = await agent._with_found_tools(ctx)
    text = out.items[-1].text_content
    assert f"<{BLOCK_TAG}>" in text and "terminal_list" in text
    assert ctx.items[-1].text_content == "qué terminales tengo abiertas"
    assert await agent._with_found_tools(out) is out  # never twice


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


@pytest.mark.asyncio
async def test_tool_call_runs_a_found_tool_and_validates_arguments():
    agent = _agent(core=["get_time"])
    await agent.rebuild()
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
    await agent.configure_tool_search(tool_search_options({"enabled": True, "core": ["get_time"]}))
    assert _names(agent) == {"get_time", "tool_call", "tool_find"}
    model = object()
    agent.search._embedder = model  # as if the hybrid index had loaded it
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
