"""The per-conversation context file, fed from the session (docs/conversation-resume.md).

Bus events become event lines without the model; before every reset the model writes the
summary with a side call. Event types are evidence sources for the summary, not a fixed list of
what matters.
"""

from __future__ import annotations

import asyncio
from datetime import datetime

from livekit.agents import RunContext, function_tool
from livekit.agents.llm import ChatContext
from loguru import logger

from eurus.adapters.livekit.llm_text import complete
from eurus.application import context_files
from eurus.application import event_types as ET

SUMMARY_TIMEOUT = 8.0
DETAIL_CAP = 160

SUMMARY_INSTRUCTIONS = """\
Write the context Eurus needs to pick this conversation up later, in at most ~120 words, in the \
language of the conversation, as plain prose or short lines.
Keep only what the user would otherwise have to explain, decide or look up again: the goal, \
decisions taken, findings, references (files, projects, sessions, windows) and what is still \
open. Choose from what was actually worked on; there is no fixed list of topics, and leave out \
details that would not help continue. Say what was confirmed and what is pending.
Code-agent sessions and windows related to the work keep their reference, purpose and last \
known state even if they were closed; describe them as they were then, never as open now.
Event lines of this conversation (HH:MM type: detail), oldest first:
{events}"""


def _short(text: object) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= DETAIL_CAP else text[: DETAIL_CAP - 1] + "…"


def event_line(kind: str, payload: dict) -> str | None:
    """`tipo: detalle` for an event worth keeping, or None."""
    if kind == ET.WINDOWS:
        info = payload.get("windows") or {}
        lines = []
        for verb, ids in (("abierta", payload.get("opened")), ("cerrada", payload.get("closed"))):
            for wid in ids or ():
                w = info.get(wid) or {}
                lines.append(f"ventana {verb}: «{_short(w.get('title'))}» ({w.get('type')}, {wid})")
        return "; ".join(lines) or None
    if kind == ET.CODE_AGENT_OUTBOX and payload.get("stage") == "sent":
        who = payload.get("label") or payload.get("session")
        return f"tarea a {who}: {_short(payload.get('text'))}"
    if kind == ET.CODE_AGENT_OUTBOX and payload.get("stage") == "replaced":
        who = payload.get("label") or payload.get("session")
        return f"tarea para {who} corregida antes de enviarse: {_short(payload.get('text'))}"
    if kind == ET.CODE_AGENT_TURN_DONE and payload.get("stage") == "received":
        who = payload.get("label") or payload.get("session")
        return f"{who} terminó: {_short(payload.get('response'))}"
    if kind == ET.TOOL_CALLED and payload.get("path"):
        if payload.get("tool") == "reading" and payload.get("action") == "start":
            return f"lectura en voz alta: {_short(payload['path'])}"
        if payload.get("tool") == "look_at_screen":
            return f"imagen vista: {_short(payload['path'])}"
    if kind == ET.FLOW_RUN:
        return (
            f"flujo {payload.get('flow')} ({payload.get('run')}): {payload.get('status')}, "
            f"etapa {payload.get('stage')}, turno {payload.get('turn')}, "
            f"criterios {payload.get('met')}/{payload.get('total')}"
        )
    if kind == ET.SESSION_RETRIEVED:
        return f"conversación reanudada por el cliente: {payload.get('messages')} mensajes"
    return None


async def summarize(llm, ctx: ChatContext, events: list[str]) -> str:
    """The summary of `ctx` (cut to the last `context_files.WINDOW` items) plus the events."""
    ctx = ctx.copy().truncate(max_items=context_files.WINDOW)
    ctx.add_message(
        role="system",
        content=[SUMMARY_INSTRUCTIONS.format(events="\n".join(events) or "(none)")],
    )
    return await asyncio.wait_for(complete(llm, ctx), SUMMARY_TIMEOUT)


def attach(runtime) -> None:
    """Event lines from the bus, and the summary before each reset (key, RPC or voice tool)."""

    async def on_event(event) -> None:
        line = event_line(event.type, event.payload)
        if line:
            context_files.note(line)

    async def before_reset() -> None:
        try:
            if context_files.KEEP > 0 and any(r == "user" for r, _ in runtime.state.messages):
                text = await summarize(
                    runtime.session.llm, runtime.agent.chat_ctx, context_files.events()
                )
                if text:
                    context_files.set_summary(text)
        except Exception as exc:  # never blocks the reset; events and any old summary stay
            logger.warning("Conversation summary not written | {!r}", exc)
        finally:
            runtime.agent.resume_offer = None  # an open offer ends with this conversation
            context_files.release()  # the new conversation gets its own id

    runtime.bus.subscribe(on_event)
    runtime.interaction.before_reset.insert(0, before_reset)


# -- offer to resume the last conversation at startup ------------------------------------------

READING_PHRASE = "Un momento, estoy leyendo de qué se trataba."
PREVIOUS_CONTEXT = """\
Context of the previous conversation, which the user chose to resume. It is history: sessions \
and windows it names were in that state then and may be closed now; do not reopen them unless \
the user asks.
{text}"""


def when(mtime: float, now: datetime | None = None) -> str:
    """When the last interaction was, as the offer says it: today (part of day), yesterday, date."""
    then, now = datetime.fromtimestamp(mtime), now or datetime.now()
    days = (now.date() - then.date()).days
    if days == 0:
        part = "morning" if then.hour < 12 else "afternoon" if then.hour < 19 else "evening"
        return f"earlier today, in the {part}"
    if days == 1:
        return "yesterday"
    return f"on {then:%A %d %B %Y}"


class ResumeOffer:
    """Open from startup until the user accepts (the tool), declines or changes topic (any other
    turn), or the conversation resets. Lines written meanwhile wait (`context_files.hold`)."""

    def __init__(self, runtime, conversation_id: str, mtime: float, messages, greeted: bool):
        self.runtime, self.id, self.when = runtime, conversation_id, when(mtime)
        self.messages = list(messages)  # transcript tail, for a file without summary
        self.turns = 0 if greeted else -1  # asleep: the offer comes with the first reply
        context_files.hold()
        self.tool = function_tool(
            self._resume,
            name="resume_last_conversation",
            description=(
                f"Resume the user's previous conversation, from {self.when}. Call it only "
                "after the user accepts your offer to pick it up; it returns its summary."
            ),
        )

    def instructions(self) -> str:
        return (
            "Instead of a greeting, ask in one sentence, in the user's language, whether they "
            f"want to pick up what they were last working on {self.when}. Do not say what it "
            "was about; wait for the answer."
        )

    async def user_turn(self) -> None:
        """The answer to the offer is the first user turn; a later one means it was not taken."""
        self.turns += 1
        if self.turns > 1:
            await self.close()

    async def close(self, conversation_id: str | None = None) -> None:
        agent = self.runtime.agent
        if agent.resume_offer is self:
            agent.resume_offer = None
            context_files.release(conversation_id)
            await agent.rebuild()

    async def _resume(self, context: RunContext) -> str:
        agent = self.runtime.agent
        if agent.resume_offer is not self:
            return "no offer open: the previous conversation was not resumed"
        await self.close(self.id)
        summary = context_files.summary(self.id)
        if not summary:
            self.runtime.session.say(READING_PHRASE)
            ctx = ChatContext.empty()
            for role, text in self.messages:
                ctx.add_message(role=role, content=text)
            try:
                summary = await summarize(self.runtime.session.llm, ctx, context_files.events())
                context_files.set_summary(summary)
            except Exception as exc:
                logger.warning("Resume summary not written | {!r}", exc)
        ctx = agent.chat_ctx.copy()
        text = context_files.read(self.id).partition("\n")[2].strip()
        ctx.add_message(role="system", content=[PREVIOUS_CONTEXT.format(text=text)])
        await agent.update_chat_ctx(ctx)
        logger.info("Conversation resumed from its context file | id={}", self.id)
        return (
            "resumed: present this to the user in two or three sentences, then continue. "
            "Sessions and windows it names are history, not open now.\n"
            + (summary or "(no summary; use the event lines now in your context)")
        )
