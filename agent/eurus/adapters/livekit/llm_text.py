"""A side call to the session's model, outside the voice turn: the whole reply as text."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from livekit.agents import llm

from eurus.adapters.livekit.tool_server import run_tool


async def complete(llm, ctx) -> str:
    parts = []
    async with llm.chat(chat_ctx=ctx) as stream:
        async for chunk in stream:
            if chunk.delta is not None and chunk.delta.content:
                parts.append(chunk.delta.content)
    return "".join(parts).strip()


async def chat_with_tools(model: Any, ctx: llm.ChatContext, tools: list) -> tuple[str, list]:
    """One model step: its text and the tool calls it asked for."""
    async with model.chat(chat_ctx=ctx, tools=tools) as stream:
        collected = await stream.collect()
    return collected.text.strip(), list(collected.tool_calls)


async def complete_with_tools(
    model: Any,
    ctx: llm.ChatContext,
    tools: dict[str, Any],
    *,
    max_steps: int,
    session: Any = None,
    chat: Callable = chat_with_tools,
    on_call: Callable[[str, bool], None] = lambda name, failed: None,
) -> tuple[str, bool]:
    text = ""
    for _ in range(max_steps):
        text, calls = await chat(model, ctx, list(tools.values()))
        if not calls:
            return text, True
        for asked in calls:
            call = llm.FunctionCall(
                call_id=asked.call_id, name=asked.name, arguments=asked.arguments
            )
            output, failed = await _answer(tools, call, session)
            on_call(call.name, failed)
            ctx.items += [
                call,
                llm.FunctionCallOutput(
                    call_id=call.call_id, name=call.name, output=output, is_error=failed
                ),
            ]
    return text, False


async def _answer(tools: dict[str, Any], call: llm.FunctionCall, session: Any) -> tuple[str, bool]:
    if call.name not in tools:
        return f"Tool '{call.name}' is not enabled here. Use: {', '.join(tools)}.", True
    try:
        return await run_tool(tools[call.name], call, session), False
    except asyncio.CancelledError:
        if asyncio.current_task().cancelling():
            raise
        return "error: cancelled", True
    except Exception as exc:
        return f"error: {exc}", True
