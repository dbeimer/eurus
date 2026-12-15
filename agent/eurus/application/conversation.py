"""Serialized conversation operations against small provider contracts."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from typing import Literal

from eurus.application import transcript
from eurus.application.ports import AudioControl, ConversationBackend, OperationResult, Reply
from eurus.application.state import ConversationState

TEXT_INSTRUCTIONS = (
    "Reply for a text conversation. Use readable text, without speech delivery tags "
    "or instructions to read aloud. Keep your identity, memory and tools."
)


class InteractionController:
    def __init__(
        self,
        state: ConversationState,
        session: ConversationBackend | None = None,
        audio: AudioControl | None = None,
    ) -> None:
        self.state, self.session, self.audio = state, session, audio
        self.task: asyncio.Task | None = None
        self.reply_task: asyncio.Task | None = None
        self.closed = False
        # Run in order at the start of every reset (voice tool, client RPC, console key).
        self.before_reset: list[Callable[[], Awaitable[None]]] = []

    @property
    def reset_failed(self) -> bool:
        return self.state.phase == "blocked"

    def _result(self, accepted: bool, code: str, detail: str = "") -> OperationResult:
        result = OperationResult(accepted, code, detail)
        self.state.result = result
        return result

    def launch(self, operation: Literal["toggle", "reset"]) -> OperationResult:
        if self.closed or self.state.transitioning:
            return self._result(False, "busy")
        if operation == "reset":
            self.state.phase = "resetting"
            self.task = asyncio.create_task(self._reset())
            return self._result(True, "reset_started")
        if operation == "toggle":
            return self.set_mode("text" if self.state.interaction_mode == "voice" else "voice")
        return self._result(False, "invalid_operation")

    def set_mode(self, target: Literal["text", "voice"]) -> OperationResult:
        if target not in ("text", "voice"):
            raise ValueError("interaction: usa text o voice")
        if self.closed or self.state.transitioning or self.reset_failed:
            return self._result(False, "blocked" if self.reset_failed else "busy")
        if target == self.state.interaction_mode:
            return self._result(False, "unchanged")
        self.state.phase = "switching"
        if target == "text":
            self.state.interaction_mode = "text"
        self.task = asyncio.create_task(self._toggle(target))
        return self._result(True, "mode_started")

    def toggle_mute(self) -> bool:
        if self.state.state == "speaking" and not self.state.muted and self.session:
            # The runtime gates the microphone while Eurus speaks; `m` reopens it to barge in.
            self.state.mic_open = True
            self.session.set_input_audio(self.state.interaction_mode == "voice")
            return self.state.muted
        self.state.muted = self.audio.toggle_mute() if self.audio else not self.state.muted
        if self.audio is None and self.session:
            self.session.set_input_audio(
                not self.state.muted
                and self.state.interaction_mode == "voice"
                and not self.state.transitioning
                and not self.reset_failed
            )
        return self.state.muted

    def _suspend_audio(self) -> None:
        if self.session:
            self.session.set_input_audio(False)
            self.session.set_output_audio(False)
        if self.audio:
            self.audio.suspend()

    def _resume_audio(self) -> None:
        if self.audio:
            self.audio.resume()
        elif self.session:
            self.session.set_output_audio(True)
            self.session.set_input_audio(not self.state.muted)

    async def _reset(self) -> OperationResult:
        state = self.state
        for hook in list(self.before_reset):
            try:
                await hook()
            except Exception:  # a failing hook must not block the reset
                logging.getLogger(__name__).exception("before_reset hook failed")
        try:
            self._suspend_audio()
            if self.session:
                self.session.clear_user_turn()
            await self._settle()
            if self.session:
                await self.session.reset()
                self.session.clear_user_turn()
                self.session.audio_policy(state.interaction_mode == "voice")
            await asyncio.sleep(0)
            if state.interaction_mode == "voice":
                self._resume_audio()
            state.clear_conversation()
            transcript.clear()  # a new conversation has nothing to resume
            state.state, state.phase = "listening", "ready"
            return self._result(True, "reset_complete")
        except Exception as exc:
            state.phase = "blocked"
            with contextlib.suppress(Exception):
                self._suspend_audio()
            return self._result(False, "reset_failed", str(exc))
        finally:
            if state.phase == "resetting":
                state.phase = "ready"

    async def _settle(self) -> None:
        if self.session:
            await self.session.interrupt(force=True)
        task = self.reply_task
        if task is not None and not task.done():
            if self.session is None:
                task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def _toggle(self, target: str) -> OperationResult:
        state = self.state
        try:
            if target == "text":
                self._suspend_audio()
                if self.session:
                    self.session.clear_user_turn()
                state.partial = ""
            await self._settle()
            if self.session:
                if target == "voice":
                    await self.session.prepare_voice()
                self.session.audio_policy(target == "voice")
            if target == "voice":
                self._resume_audio()
                state.interaction_mode = "voice"
            state.state = "listening"
            return self._result(True, "mode_complete")
        except Exception as exc:
            state.interaction_mode = "text"
            with contextlib.suppress(Exception):
                self._suspend_audio()
            with contextlib.suppress(Exception):
                if self.session:
                    self.session.audio_policy(False)
            return self._result(False, "mode_failed", str(exc))
        finally:
            state.phase = "ready"

    async def interrupt(self) -> OperationResult:
        if self.state.transitioning or self.reset_failed:
            return self._result(False, "busy")
        try:
            await self._settle()
            return self._result(True, "interrupted")
        except Exception as exc:
            return self._result(False, "interrupt_failed", str(exc))

    def submit(self, text: str) -> OperationResult:
        state = self.state
        if not text.strip():
            return self._result(False, "empty")
        if self.reset_failed:
            return self._result(False, "blocked")
        if state.transitioning or state.busy or state.state in ("thinking", "speaking"):
            return self._result(False, "busy")
        if self.closed or state.interaction_mode != "text":
            return self._result(False, "unavailable")
        try:
            handle = self._start_reply(text.strip())
        except Exception as exc:
            return self._result(False, "submit_failed", str(exc))
        state.phase = "replying"
        self.reply_task = asyncio.create_task(self._finish_reply(handle))
        return self._result(True, "reply_started")

    def _start_reply(self, text: str) -> Reply:
        if self.session is None:
            raise RuntimeError("session_unavailable")
        self.session.audio_policy(False)
        return self.session.generate_reply(user_input=text, instructions=TEXT_INSTRUCTIONS)

    async def _finish_reply(self, handle: Reply) -> OperationResult:
        try:
            await handle
            if error := handle.exception():
                raise error
            return self._result(True, "reply_complete")
        except Exception as exc:
            return self._result(False, "reply_failed", str(exc))
        finally:
            if self.state.phase == "replying":
                self.state.phase = "ready"
                self.state.state = "listening"

    async def aclose(self) -> OperationResult:
        self.closed = True
        for task in (self.task, self.reply_task):
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        self.state.phase = "closed"
        return self._result(True, "closed")
