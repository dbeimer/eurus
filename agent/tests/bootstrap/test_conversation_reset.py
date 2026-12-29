import asyncio
from io import StringIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from livekit.agents import Agent, AgentSession, function_tool, llm
from livekit.agents.utils import http_context
from livekit.agents.voice.generation import INSTRUCTIONS_MESSAGE_ID
from livekit.plugins import openai
from rich.console import Console

from eurus.adapters.audio.local import LocalAudio
from eurus.adapters.livekit.backend import LiveKitBackend
from eurus.adapters.livekit.context import reset_context
from eurus.application.conversation import InteractionController
from eurus.application.events import RuntimeEvent
from eurus.application.state import ConversationState
from eurus.presentation.console.demo import DemoInteractionController
from eurus.presentation.console.input import handle_key
from eurus.presentation.console.view import ConsoleView


def fake_session():
    context = llm.ChatContext()
    context.add_message(
        role="system", content="identity and durable memory", id=INSTRUCTIONS_MESSAGE_ID
    )
    context.add_message(role="user", content="old secret")
    context.items.extend(
        [
            llm.FunctionCall(call_id="call1", name="clock", arguments="{}"),
            llm.FunctionCallOutput(
                call_id="call1", name="clock", output="old result", is_error=False
            ),
        ]
    )
    agent = Agent(instructions="identity", chat_ctx=context)
    executor = SimpleNamespace(drain=AsyncMock(), _pending_updates=[], _reply_task=None)
    activity = SimpleNamespace(
        _tool_executor=executor,
        _speech_tasks=[],
        _rt_session=None,
    )
    session = Mock(
        current_agent=agent,
        _activity=activity,
        interrupt=AsyncMock(),
    )
    return session


@pytest.mark.asyncio
async def test_reset_discards_turns_and_tool_results_keeps_base_context():
    session = fake_session()
    agent = session.current_agent
    await reset_context(session)
    assert session.current_agent is agent
    assert [(m.role, m.text_content) for m in agent.chat_ctx.items] == [
        ("system", "identity and durable memory"),
    ]
    assert agent.instructions == "identity"
    session.llm.forget.assert_called_once_with()


@pytest.mark.asyncio
async def test_reset_keeps_only_instructions_not_notices_nor_summaries():
    class Quiet(Agent):
        async def llm_node(self, chat_ctx, tools, model_settings):
            yield "ok"

    agent = Quiet(instructions="identity")
    session = AgentSession(llm=openai.LLM(api_key="unused"))
    async with http_context.open():
        await session.start(agent)
        try:
            ctx = agent.chat_ctx.copy()
            ctx.add_message(role="system", content="[notification] agente terminó")
            ctx.add_message(role="developer", content="Summary of this conversation so far")
            ctx.add_message(role="user", content="old secret")
            await agent.update_chat_ctx(ctx)
            await reset_context(session)
            left = [(m.id, m.text_content) for m in agent.chat_ctx.items if m.type == "message"]
            assert left == [(INSTRUCTIONS_MESSAGE_ID, "identity")]
        finally:
            await session.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["voice", "text"])
async def test_reset_serializes_waits_for_tools_and_preserves_audio_preferences(mode):
    state = ConversationState()
    state.interaction_mode = mode
    state.message("user", "old")
    state.activity.append("old tool")
    draft = "old draft"
    state.partial = "old audio"
    session = fake_session()
    audio = Mock(muted=True)
    finished = asyncio.Event()

    async def drain():
        await finished.wait()
        # Events from the old tool must not reach the new state.
        state.message("assistant", "late old reply")
        await state.on_event(RuntimeEvent("TOOL_RESULT", {"result": "late"}))

    session._activity._tool_executor.drain.side_effect = drain
    controller = InteractionController(state, LiveKitBackend(session), audio)
    assert controller.launch("reset")
    assert not controller.launch("reset")
    assert not controller.launch("toggle")
    assert not controller.submit(draft)
    await asyncio.sleep(0)
    assert state.resetting
    assert draft == "old draft"
    assert list(state.messages) == [("user", "old")]
    finished.set()
    await controller.task
    assert not state.messages and not state.activity
    assert state.partial == ""
    assert state.interaction_mode == mode
    assert not state.resetting and not state.transitioning
    assert not state.discard_events
    assert audio.muted
    audio.suspend.assert_called_once()
    assert audio.resume.call_count == (mode == "voice")
    session.generate_reply.assert_not_called()
    assert session.clear_user_turn.call_count == 2
    assert state.result.code == "reset_complete"
    await controller.aclose()


@pytest.mark.asyncio
async def test_reset_failure_preserves_view_blocks_turns_and_can_retry():
    session = fake_session()
    state = ConversationState()
    state.interaction_mode = "text"
    state.message("user", "old")
    draft = "unsent"
    controller = InteractionController(state, LiveKitBackend(session), Mock())
    session.current_agent.update_chat_ctx = AsyncMock(side_effect=RuntimeError("provider error"))
    controller.launch("reset")
    await controller.task
    assert draft == "unsent" and list(state.messages) == [("user", "old")]
    assert "provider error" in state.result.detail
    assert controller.reset_failed and state.discard_events
    assert not controller.submit(draft)
    assert not controller.launch("toggle")
    session.generate_reply.assert_not_called()
    session.input.set_audio_enabled.assert_called_with(False)
    session.current_agent.update_chat_ctx.side_effect = None
    controller.launch("reset")
    await controller.task
    assert not controller.reset_failed
    assert not state.messages and not hasattr(state, "draft")
    await controller.aclose()


@pytest.mark.asyncio
async def test_demo_reset_cancels_pending_reply_and_script():
    state = ConversationState()
    state.interaction_mode = "text"
    state.state = "listening"
    controller = DemoInteractionController(state)
    controller.demo_task = asyncio.create_task(asyncio.Event().wait())
    draft = "old"
    controller.submit(draft)
    controller.launch("reset")
    await controller.task
    await asyncio.sleep(0.15)
    assert controller.demo_task.cancelled()
    assert controller.reply_task.cancelled()
    assert not state.messages
    draft = "new"
    assert controller.submit(draft)
    await controller.reply_task
    assert list(state.messages)[0] == ("user", "new")
    await controller.aclose()


@pytest.mark.parametrize("mode,logs", [("voice", False), ("text", False), ("text", True)])
def test_new_conversation_keyboard_does_not_reserve_text_letters(mode, logs):
    view = ConsoleView()
    view.model.interaction_mode = mode
    view.show_logs = logs
    controller = Mock()
    controls = {"interaction": controller}
    handle_key("\x0e", view, asyncio.Event(), controls)
    controller.launch.assert_called_once_with("reset")
    assert not view.show_logs
    controller.reset_mock()
    handle_key("c", view, asyncio.Event(), controls)
    if mode == "voice":
        controller.launch.assert_called_once_with("reset")
    else:
        controller.launch.assert_not_called()
        assert view.draft == "c"


@pytest.mark.parametrize("width,height", [(45, 18), (110, 30)])
def test_reset_controls_and_status_render_in_text(width, height):
    view = ConsoleView()
    view.model.interaction_mode = "text"
    view.model.phase = "resetting"
    output = StringIO()
    Console(file=output, width=width, height=height).print(view.render(width, height))
    assert "Ctrl+N" in output.getvalue()
    assert "Nueva conversación" in output.getvalue()
    assert "MIC" not in output.getvalue()


@pytest.mark.asyncio
async def test_pipeline_next_model_input_excludes_old_exchange_and_tools(monkeypatch):
    contexts = []

    @function_tool
    async def clock() -> str:
        """Return time."""
        return "now"

    class TestAgent(Agent):
        async def llm_node(self, chat_ctx, tools, model_settings):
            contexts.append(chat_ctx.copy())
            yield "answer"

    agent = TestAgent(instructions="identity and durable preferences", tools=[clock])
    session = AgentSession(llm=openai.LLM(api_key="unused"), tts=openai.TTS(api_key="unused"))
    audio = LocalAudio(session)
    monkeypatch.setattr(session.tts, "stream", Mock(side_effect=AssertionError("no TTS")))
    state = ConversationState()
    state.interaction_mode = "text"
    state.state = "listening"
    controller = InteractionController(state, LiveKitBackend(session), audio)
    try:
        async with http_context.open():
            await session.start(agent=agent)
            audio.suspend()
            draft = "old secret"
            assert controller.submit(draft)
            await asyncio.wait_for(controller.reply_task, 3)
            context = agent.chat_ctx.copy()
            context.items.extend(
                [
                    llm.FunctionCall(call_id="call1", name="clock", arguments="{}"),
                    llm.FunctionCallOutput(
                        call_id="call1", name="clock", output="old tool result", is_error=False
                    ),
                ]
            )
            await agent.update_chat_ctx(context)
            assert controller.launch("reset")
            await asyncio.wait_for(controller.task, 3)
            assert not controller.reset_failed, state.result.detail
            assert len(contexts) == 1  # reset generates no automatic reply
            draft = "new topic"
            assert controller.submit(draft)
            await asyncio.wait_for(controller.reply_task, 3)
            assert len(contexts) == 2
            final = contexts[-1]
            assert not any(i.type.startswith("function_call") for i in final.items)
            texts = [i.text_content for i in final.items if i.type == "message"]
            assert "new topic" in texts and "old secret" not in texts and "answer" not in texts
            assert "identity and durable preferences" in texts
            assert agent.tools == [clock]
            assert session.current_agent is agent
            session.tts.stream.assert_not_called()
    finally:
        await controller.aclose()
        audio.close()
        await session.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("reject_delete", [False, True])
async def test_realtime_reset_waits_for_server_deletions_and_detects_rejections(
    monkeypatch, reject_delete
):
    from livekit.agents.llm._realtime.openai import RealtimeSession

    # Real SDK protocol/session, with the websocket replaced by local acknowledgements.
    monkeypatch.setattr(RealtimeSession, "_main_task", AsyncMock())
    events = []

    def send(stream, event):
        if isinstance(event, dict):
            events.append(event)
            return
        event = event.model_dump(exclude_none=True)
        events.append(event)
        if event["type"] == "conversation.item.delete":
            future = stream._item_delete_future[event["item_id"]]
            if reject_delete:
                future.set_exception(RuntimeError("server rejected deletion"))
            else:
                stream._handle_conversion_item_deleted(SimpleNamespace(item_id=event["item_id"]))
        elif event["type"] == "conversation.item.create":
            item = event["item"]
            assert item["type"] == "message"
            message = llm.ChatMessage(
                id=item["id"],
                role=item["role"],
                content=[part["text"] for part in item["content"]],
            )
            previous = event.get("previous_item_id")
            stream._remote_chat_ctx.insert(None if previous == "root" else previous, message)
            stream._item_create_future[item["id"]].set_result(None)

    monkeypatch.setattr(RealtimeSession, "send_event", send)
    model = openai.realtime.RealtimeModel(api_key="unused", modalities=["text"])
    session = AgentSession(llm=model)
    agent = Agent(instructions="identity and durable memory")
    state = ConversationState()
    state.interaction_mode = "text"
    state.state = "listening"
    controller = InteractionController(state, LiveKitBackend(session))
    try:
        async with http_context.open():
            await session.start(agent=agent)
            stream = session._activity._rt_session
            old = llm.ChatContext()
            old.add_message(role="user", content="old secret")
            old.add_message(role="assistant", content="old answer")
            previous = None
            for item in old.items:
                stream._remote_chat_ctx.insert(previous, item)
                previous = item.id
            await agent.update_chat_ctx(old)
            state.message("user", "old secret")
            draft = "unsent"
            events.clear()
            controller.launch("reset")
            await asyncio.wait_for(controller.task, 3)
            deletions = [e for e in events if e["type"] == "conversation.item.delete"]
            assert {e["item_id"] for e in deletions} == {i.id for i in old.items}
            if reject_delete:
                assert controller.reset_failed
                assert draft == "unsent" and state.messages
                assert "servidor conserva" in state.result.detail
                assert not controller.submit(draft)
            else:
                assert not controller.reset_failed, state.result.detail
                assert not stream.chat_ctx.items
                assert model._opts.modalities == stream._opts.modalities == ["text"]
                assert not any(e["type"] == "response.create" for e in events)
                # Next turn is synchronized from a context containing only the new message.
                next_turn = agent.chat_ctx.copy()
                next_turn.add_message(role="user", content="new topic")
                await agent.update_chat_ctx(next_turn)
                assert [i.text_content for i in stream.chat_ctx.items] == ["new topic"]
                assert stream._instructions == "identity and durable memory"
    finally:
        await controller.aclose()
        await session.aclose()


# ─── Tool contexts leave on reset (add-tool-contexts, design D10) ─────────────────────


@pytest.mark.asyncio
async def test_reset_releases_every_context_with_one_publication():
    from eurus.adapters.livekit.session import SessionRuntime
    from eurus.agent.agent import EurusVoiceAgent
    from eurus.bootstrap.local import reset_contexts

    class Quiet(EurusVoiceAgent):
        async def llm_node(self, chat_ctx, tools, model_settings):
            yield "ok"

    agent = Quiet()
    session = AgentSession(llm=openai.LLM(api_key="unused"))
    runtime = SessionRuntime(session, ConversationState(interaction_mode="text"))
    runtime.agent = agent  # as open_runtime does
    try:
        async with http_context.open():
            await runtime.start(agent)
            runtime.interaction.before_reset.append(reset_contexts(runtime))
            fresh = {t.id for t in agent.tools}
            assert "skill_manage" not in fresh
            agent.registry.activate({"code", "pdf", "admin"}, "test")
            await agent.rebuild()
            assert {"skill_manage", "pdf_comments"} <= {t.id for t in agent.tools}
            agent.update_tools = AsyncMock(wraps=agent.update_tools)
            assert runtime.interaction.launch("reset")
            await asyncio.wait_for(runtime.interaction.task, 3)
            assert not runtime.interaction.reset_failed
            assert {t.id for t in agent.tools} == fresh
            assert agent.registry.active == set()
            assert agent.update_tools.await_count == 1
    finally:
        await runtime.aclose()


@pytest.mark.asyncio
async def test_open_runtime_registers_the_context_reset_hook(monkeypatch):
    from eurus.bootstrap import local
    from eurus.config.settings import settings_from_dict

    monkeypatch.setenv("EURUS_OPENAI_API_KEY", "unused")
    async with local.open_runtime(settings_from_dict({})) as runtime:
        hooks = runtime.interaction.before_reset
        # The conversation summary runs first, while the history is still there.
        names = [h.__qualname__.split(".")[0] for h in hooks]
        assert names == ["attach", "ContextView", "reset_contexts"]


@pytest.mark.asyncio
async def test_reset_hook_clears_and_publishes_a_new_reset_attribute():
    import asyncio

    from eurus.bootstrap.worker import RESET_ATTRIBUTE, _reset_hook

    calls, published = [], []

    class Participant:
        async def set_attributes(self, attrs):
            published.append(attrs)

    class Runtime:
        def _spawn(self, coro):
            return asyncio.ensure_future(coro)

    async def clear():
        calls.append("clear")

    hook = _reset_hook(Participant(), Runtime(), clear)
    await hook()
    await asyncio.sleep(0)
    await hook()
    await asyncio.sleep(0)
    assert calls == ["clear", "clear"]
    assert len(published) == 2
    assert published[0][RESET_ATTRIBUTE] != published[1][RESET_ATTRIBUTE]


def voice_runtime(monkeypatch, *codes):
    """A SessionRuntime with its events bound and a `compact` that answers `codes` in turn."""
    from eurus.adapters.livekit import session as sessions

    callbacks, answers, calls = {}, list(codes), []
    fake = Mock(user_state="listening")
    fake.on = lambda name: lambda cb: callbacks.__setitem__(name, cb)
    runtime = sessions.SessionRuntime(fake)

    async def compact(rt):
        calls.append(rt)
        return answers.pop(0)

    monkeypatch.setattr(sessions, "compact", compact)
    runtime._bind_events()

    async def turn(*states):
        for state in states:
            callbacks["agent_state_changed"](SimpleNamespace(new_state=state))
        while runtime._event_tasks:
            await asyncio.gather(*runtime._event_tasks)
            await asyncio.sleep(0)

    return runtime, fake, calls, turn


@pytest.mark.asyncio
async def test_voice_compact_runs_once_eurus_finishes_speaking(monkeypatch):
    from eurus.agent.agent import EurusVoiceAgent

    runtime, session, calls, turn = voice_runtime(monkeypatch, "busy", "compacted")
    agent = EurusVoiceAgent()
    assert await agent.compact_conversation(None) == "unavailable"
    agent.conversation = runtime.state
    assert (await agent.compact_conversation(None)).startswith("ok")
    assert "compact_conversation" in {t.id for t in agent.tools}
    await turn("speaking")
    assert calls == []
    await turn("listening")  # the user got ahead: it waits for the next silence
    assert len(calls) == 1 and runtime.state.compact_requested == "voice"
    session.generate_reply.assert_not_called()
    await turn("speaking", "listening")
    assert len(calls) == 2 and not runtime.state.compact_requested
    assert "compacted" in session.generate_reply.call_args.kwargs["instructions"]
    await turn("speaking", "listening")
    assert len(calls) == 2  # once


@pytest.mark.asyncio
async def test_voice_compact_that_fails_says_so_and_changes_nothing(monkeypatch):
    from eurus.adapters.livekit import conversation_context
    from eurus.adapters.livekit import session as sessions

    runtime, session, _, turn = voice_runtime(monkeypatch)
    monkeypatch.setattr(sessions, "compact", conversation_context.compact)
    monkeypatch.setattr(
        conversation_context, "summarize", AsyncMock(side_effect=TimeoutError("lento"))
    )
    context = llm.ChatContext()
    context.add_message(role="user", content="lo que hablamos")
    runtime.agent = SimpleNamespace(chat_ctx=context, update_chat_ctx=AsyncMock())
    runtime.state.compact_requested = "voice"
    await turn("speaking", "listening")
    runtime.agent.update_chat_ctx.assert_not_awaited()
    session.llm.forget.assert_not_called()
    assert "stays whole" in session.generate_reply.call_args.kwargs["instructions"]


@pytest.mark.asyncio
async def test_the_agent_tidies_its_history_only_in_a_silence(monkeypatch):
    from eurus.adapters.livekit import session as sessions

    monkeypatch.setattr(sessions, "QUIET", 0.01)
    runtime, session, _, turn = voice_runtime(monkeypatch)
    runtime.agent = SimpleNamespace(tidy=AsyncMock())
    await turn("listening", "thinking")
    await asyncio.sleep(0.03)
    runtime.agent.tidy.assert_not_awaited()  # Eurus is answering
    session.user_state = "speaking"
    await turn("listening")
    await asyncio.sleep(0.03)
    runtime.agent.tidy.assert_not_awaited()
    session.user_state = "listening"
    await turn("speaking", "listening")
    await asyncio.sleep(0.03)
    runtime.agent.tidy.assert_awaited_once_with()
