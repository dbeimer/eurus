"""Minimal host/provider contracts; no SDK or presentation types."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

# (connection id, refresh) -> the app's reply: {ok, access_token, expires_at} or {ok: False, code}.
TokenSource = Callable[[str, bool], Awaitable[dict]]


@dataclass(frozen=True)
class OperationResult:
    accepted: bool
    code: str
    detail: str = ""

    def __bool__(self) -> bool:
        return self.accepted


class Reply(Awaitable[None], Protocol):
    def exception(self) -> BaseException | None: ...


class ConversationBackend(Protocol):
    def set_input_audio(self, enabled: bool) -> None: ...
    def set_output_audio(self, enabled: bool) -> None: ...
    def audio_policy(self, enabled: bool) -> None: ...
    def clear_user_turn(self) -> None: ...
    def generate_reply(self, *, user_input: str, instructions: str) -> Reply: ...
    async def interrupt(self, *, force: bool) -> None: ...
    async def reset(self) -> None: ...
    async def prepare_voice(self) -> None: ...


class AudioControl(Protocol):
    def suspend(self) -> None: ...
    def resume(self) -> None: ...
    def toggle_mute(self) -> bool: ...
    def close(self) -> None: ...


class ListeningPublisher(Protocol):
    """Receives the wake state ("asleep" / "awake") on every change (eurus/application/wake.py)."""

    def __call__(self, state: str) -> None: ...


class Playout(Protocol):
    async def wait_for_playout(self) -> None: ...


class VoicePort(Protocol):
    """What the proactive queue needs from the voice session (eurus/application/proactive.py)."""

    def is_safe(self) -> bool: ...  # listening, nothing playing, the user silent
    def speech(self) -> Playout | None: ...  # the speech still playing, if any
    def wake(self) -> None: ...
