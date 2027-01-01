"""Conversation data without presentation state or provider dependencies."""

from collections import deque
from dataclasses import dataclass, field
from typing import Literal
from uuid import uuid4

from eurus.application.events import RuntimeEvent
from eurus.application.ports import OperationResult

Phase = Literal["ready", "switching", "resetting", "replying", "blocked", "closed"]


@dataclass
class ConversationState:
    state: str = "connecting"
    muted: bool = False
    mic_open: bool = True  # False while the runtime gates the microphone (Eurus speaking).
    interaction_mode: str = "voice"
    bridge: str | None = None  # ACP session the user talks to directly, if any
    bridge_label: str = ""  # project folder of that session, for displays
    bridge_cwd: str = ""  # its project path (the repo for a worktree), to silence `specs`
    phase: Phase = "ready"
    reset_requested: bool = False  # the model asked; runs once its reply finishes playing
    # "voice" (the user asked) or "resume" (a long saved conversation came back); runs once the
    # reply finishes playing
    compact_requested: str = ""
    continue_requested: bool = False  # tool_context enabled a context: chain one more turn
    sleep_requested: bool = False  # the `sleep` tool ran: Eurus sleeps once its reply plays
    partial: str = ""
    assistant_partial: str = ""
    error: str = ""
    revision: int = 0
    context_tokens: int = 0  # prompt of the last model call
    context_window: int | None = None  # tokens the model accepts; None = unknown
    running_tools: dict[str, str] = field(default_factory=dict)  # call_id → name, while running
    doing: str = ""  # a tool of the ACP brain itself, as a phrase (`application/doing.py`)
    conversation_id: int = 0
    session_id: str = field(default_factory=lambda: uuid4().hex)
    result: OperationResult = field(default_factory=lambda: OperationResult(True, "ready"))
    messages: deque[tuple[str, str]] = field(default_factory=lambda: deque(maxlen=100))
    activity: deque[RuntimeEvent] = field(default_factory=lambda: deque(maxlen=40))

    @property
    def context_used(self) -> float:
        if not self.context_window:
            return 0.0
        return max(0.0, min(1.0, self.context_tokens / self.context_window))

    @property
    def transitioning(self) -> bool:
        return self.phase in ("switching", "resetting")

    @property
    def resetting(self) -> bool:
        return self.phase == "resetting"

    @property
    def discard_events(self) -> bool:
        return self.phase in ("resetting", "blocked", "closed")

    @property
    def busy(self) -> bool:
        return self.phase == "replying"

    def message(self, role: str, text: str) -> None:
        if role == "assistant" and not self.discard_events:
            self.assistant_partial = ""
        if not self.discard_events and text.strip():
            self.messages.append((role, text))
            self.revision += 1

    async def on_event(self, event: RuntimeEvent) -> None:
        if self.discard_events:
            return
        if event.session_id != self.session_id or event.conversation_id != self.conversation_id:
            return
        if event.type.startswith(
            ("TOOL_", "WEB_", "TERMINAL_", "MEMORY_", "SKILL_", "CODE_AGENT_")
        ):
            self.activity.append(event)

    def clear_conversation(self) -> None:
        self.messages.clear()
        self.activity.clear()
        self.partial = ""
        self.assistant_partial = ""
        self.bridge, self.bridge_label, self.bridge_cwd = None, "", ""
        self.reset_requested = False
        self.compact_requested = ""
        self.continue_requested = False
        self.context_tokens = 0
        self.running_tools.clear()
        self.doing = ""
        self.revision += 1
        self.conversation_id += 1
