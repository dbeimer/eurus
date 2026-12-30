"""A guest: another agent, with its own model, that takes the conversation for one activity and
gives it back to Eurus (docs/guests.md). Eurus hands over with `hand_over`; the guest returns
the same Eurus instance with `back_to_eurus`.
"""

from livekit.agents import NOT_GIVEN, Agent, StopResponse, function_tool, llm

from eurus.agent.tool_search import ATTACHED, NOTICE

GUEST_NOTE = (
    "You are a guest in Eurus's conversation. When the user is done or asks for Eurus, call "
    "`back_to_eurus` with a one-sentence summary."
)


def shared_turns(chat_ctx, count: int):
    """The last `count` things the user and Eurus said: text only, no tools, images or notes."""
    said = [
        (item.role, item.text_content)
        for item in chat_ctx.items
        if item.type == "message"
        and item.role in ("user", "assistant")
        and item.text_content
        and not {ATTACHED, NOTICE} & set(item.extra or {})
    ]
    ctx = llm.ChatContext()
    for role, text in said[-count:] if count else []:
        ctx.add_message(role=role, content=text)
    return ctx


class GuestAgent(Agent):
    # ponytail: while a guest speaks, whatever acts on `session.current_agent` (a reset, a
    # typed message, a code agent's spoken summary) reaches the guest, not Eurus. Only the
    # proactive queue waits (`LiveKitVoice.is_safe`); route the rest when a guest needs it.
    def __init__(self, name: str, options: dict, main, model=None, reason: str = "") -> None:
        self.guest, self.main = name, main
        why = f"\nEurus handed you the conversation because: {reason}" if reason else ""
        super().__init__(
            instructions=f"{options['instructions']}\n\n{GUEST_NOTE}{why}",
            chat_ctx=shared_turns(main.chat_ctx, options["share_turns"]),
            llm=model if model is not None else NOT_GIVEN,  # None: the session's own
        )

    async def on_user_turn_completed(self, turn_ctx, new_message) -> None:
        if self.main.dictation:
            raise StopResponse()  # the transcript already reached the client's input
        if self.main.wake is not None:  # a turn with the guest keeps Eurus awake for the return
            self.main.wake.set_awake(True)
            self.main.wake.user_turn()

    @function_tool()
    async def back_to_eurus(self, summary: str):
        """
        Give the conversation back to Eurus. Say goodbye in a few words.

        Args:
            summary: One sentence for Eurus on what you did with the user.
        """
        await self.main.note(f"[guest `{self.guest}` handed back: {summary}]")
        return self.main, "back with Eurus"
