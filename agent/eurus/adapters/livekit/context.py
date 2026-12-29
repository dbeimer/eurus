"""Conversation reset helpers for LiveKit 1.8; review private drain access on upgrades."""

import asyncio

from livekit.agents import AgentSession, llm
from livekit.agents.voice.generation import INSTRUCTIONS_MESSAGE_ID


def forget(session) -> None:
    """The history was replaced: a brain that keeps its own copy (ACP) starts clean next turn."""
    drop = getattr(session.llm, "forget", None)
    if drop is not None:
        drop()


async def reset_context(session: AgentSession) -> None:
    # interrupt() alone finishes playout, but tools may still be running. Drain
    # tools and their reply deliveries before replacing local AND remote context.
    activity = session._activity
    if activity is None:
        raise RuntimeError("La sesión todavía no está lista")
    while True:
        await activity._tool_executor.drain()
        # Deferred tool continuations belong to the old conversation. Drop them
        # after tools finish instead of generating another billable old reply.
        executor = activity._tool_executor
        executor._pending_updates.clear()
        reply = executor._reply_task
        if reply is not None and not reply.done():
            reply.cancel()
            await asyncio.gather(reply, return_exceptions=True)
        await session.interrupt(force=True)
        tasks = [task for task in activity._speech_tasks if not task.done()]
        if not tasks:
            break
        await asyncio.gather(*(asyncio.shield(task) for task in tasks), return_exceptions=True)
        await session.interrupt(force=True)
    agent = session.current_agent
    # Only the instructions, which the SDK manages: notices and summaries are system messages
    # too, and they belong to the old conversation.
    context = llm.ChatContext(
        items=[item for item in agent.chat_ctx.items if item.id == INSTRUCTIONS_MESSAGE_ID]
    )
    await agent.update_chat_ctx(context)
    forget(session)
    # The SDK logs some rejected Realtime deletions instead of raising. Check
    # acknowledged remote state so a partial reset cannot look successful.
    if activity._rt_session is not None:
        retained = {item.id for item in context.items}
        if any(item.id not in retained for item in activity._rt_session.chat_ctx.items):
            raise RuntimeError("El servidor conserva mensajes de la conversación anterior")
