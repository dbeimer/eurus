"""Display LiveKit's incremental text while preserving its existing output chain."""

from livekit.agents.voice import io

from eurus.application.state import ConversationState


class ConsoleTextOutput(io.TextOutput):
    def __init__(self, state: ConversationState, next_in_chain=None):
        super().__init__(label="eurus-console", next_in_chain=next_in_chain)
        self.state = state
        self._new_segment = True
        self._conversation_id = state.conversation_id

    async def capture_text(self, text: str) -> None:
        if self._new_segment:
            self._conversation_id = self.state.conversation_id
            self.state.assistant_partial = ""
            self._new_segment = False
        if not self.state.discard_events and self._conversation_id == self.state.conversation_id:
            self.state.assistant_partial += text
            self.state.revision += 1
        if self.next_in_chain:
            await self.next_in_chain.capture_text(text)

    def flush(self) -> None:
        self._new_segment = True
        if self.next_in_chain:
            self.next_in_chain.flush()
