from livekit.agents.llm import ChatContext, FunctionCall, FunctionCallOutput

from eurus.agent.agent import CONTINUE_NOTE, end_with_user_turn


def test_trailing_assistant_message_gets_a_user_note():
    ctx = ChatContext.empty()
    ctx.add_message(role="user", content="retoma")
    ctx.items.append(FunctionCall(call_id="c", name="t", arguments="{}"))
    ctx.items.append(FunctionCallOutput(call_id="c", name="t", output="ok", is_error=False))
    ctx.add_message(role="assistant", content="Un momento")
    ctx.add_message(role="system", content="contexto previo")
    out = end_with_user_turn(ctx)
    assert out.items[-1].role == "user" and out.items[-1].text_content == CONTINUE_NOTE
    assert len(ctx.items) == 5  # the caller's context is untouched


def test_user_or_tool_result_last_is_left_alone():
    ctx = ChatContext.empty()
    ctx.add_message(role="user", content="hola")
    assert end_with_user_turn(ctx) is ctx
    ctx.items.append(FunctionCall(call_id="c", name="t", arguments="{}"))
    ctx.items.append(FunctionCallOutput(call_id="c", name="t", output="ok", is_error=False))
    assert end_with_user_turn(ctx) is ctx
