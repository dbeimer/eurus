"""When Eurus attends what it hears: asleep until "Eurus", awake until told or left in silence.

Pure state (stdlib, injected clock) so the rules are tested without LiveKit or models. The
turn's text decides (name among the first words or as the closing vocative); with an acoustic
model its detection must also open a short candidate window first. See docs/wake-word.md.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from eurus.application.bridge import addressed_to_assistant
from eurus.application.ports import ListeningPublisher

ASLEEP = "asleep"
AWAKE = "awake"
CANDIDATE_SECONDS = 3.0  # covers the VAD end-of-speech wait plus Whisper on the phrase
HOLD_SECONDS = 5.0  # after the user's voice stops: the end-of-turn wait plus the transcript


class WakeState:
    def __init__(
        self,
        *,
        name: str = "Eurus",
        aliases: tuple[str, ...] | list[str] = (),
        threshold: float = 0.8,
        sleep_after: float = 120,
        reply_window: float = 15,
        clock: Callable[[], float] = time.monotonic,
        on_change: ListeningPublisher | None = None,
        acoustic: bool = True,
    ) -> None:
        self.name, self.aliases, self.threshold = name, tuple(aliases), threshold
        self.sleep_after, self.reply_window = sleep_after, reply_window
        self.clock = clock
        self.on_change = on_change
        self.acoustic = acoustic  # False: the transcript alone wakes Eurus, no detector window
        # async (text) -> bool | None: does an asleep turn naming Eurus speak to it? None = unsure
        self.classify = None
        self.state = ASLEEP
        self._candidate_until = 0.0
        self._last = clock()  # end of the last user turn or Eurus speech
        self._previous_last = self._last
        self._reply_until: float | None = None
        self._window_woke = False  # the reply window woke Eurus: close it back to sleep
        self._hold_until = 0.0  # the user is speaking, or just was: no sleep meanwhile
        self._ignored = False  # the last turn was not for Eurus: its thinking keeps nothing awake

    @property
    def awake(self) -> bool:
        return self.state == AWAKE

    def _set(self, state: str) -> None:
        if state == AWAKE:
            self._last = self.clock()
        else:
            self._reply_until, self._window_woke = None, False
        self._candidate_until = 0.0
        if state != self.state:
            self.state = state
            if self.on_change is not None:
                self.on_change(state)

    def detected(self) -> None:
        """The detector heard the word: the phrase in flight may wake Eurus."""
        self._candidate_until = self.clock() + CANDIDATE_SECONDS

    def mentioned(self, text: str) -> bool:
        """The name (or an alias) anywhere in the turn: worth asking `classify`."""
        words = len(text.split())  # tail_words covering every word = anywhere
        return (
            addressed_to_assistant(text, self.name, self.aliases, self.threshold, words) is not None
        )

    def accepts_turn(self, text: str, addressed: bool | None = None) -> bool:
        """Whether a finished user turn is attended; wakes Eurus when it is addressed to it.

        `addressed` is the classifier's verdict; None falls back to the name-position rule."""
        if self.awake:
            return True
        candidate = not self.acoustic or self.clock() <= self._candidate_until
        if addressed is None:
            addressed = bool(
                addressed_to_assistant(text, self.name, self.aliases, self.threshold, 1)
            )
        if candidate and addressed:
            self._set(AWAKE)
            return True
        self._candidate_until = 0.0
        return False

    def user_turn(self) -> None:
        """An attended turn: restart the silence timer and settle an open reply window."""
        self._previous_last, self._last = self._last, self.clock()
        self._reply_until, self._window_woke, self._ignored = None, False, False

    def turn_ignored(self) -> None:
        """The model chose silence (`stay_silent`): that turn does not keep Eurus awake."""
        self._last, self._ignored = self._previous_last, True

    def sleep_requested(self) -> None:
        """The `sleep` tool's turn finished playing: go to sleep without speaking."""
        self._set(ASLEEP)

    def agent_speech_done(self, expects_reply: bool) -> None:
        """A proactive line finished; a question opens the reply window, even asleep."""
        self._last = self.clock()
        if not expects_reply:
            return
        if not self.awake:
            self._set(AWAKE)
            self._window_woke = True
        self._reply_until = self.clock() + self.reply_window

    def set_awake(self, awake: bool) -> None:
        """Manual toggle from the client: like hearing the word without an order."""
        self._set(AWAKE if awake else ASLEEP)

    def tick(self, agent_state: str = "listening", user_speaking: bool = False) -> None:
        """Once a second: sleep after the reply window or the silence timer runs out.

        Real inactivity only: Eurus speaking, thinking or working restarts the timer, and the
        user's voice holds it (it does not restart it: a voice that turns out not to be for
        Eurus, `turn_ignored`, must not keep it awake)."""
        now = self.clock()
        if agent_state == "speaking" or (agent_state == "thinking" and not self._ignored):
            self._last = now
        if user_speaking:
            self._hold_until = now + HOLD_SECONDS
        if not self.awake or agent_state in ("thinking", "speaking") or now < self._hold_until:
            return
        if self._reply_until is not None:
            if now < self._reply_until:
                return
            woke, self._reply_until, self._window_woke = self._window_woke, None, False
            if woke:
                self._set(ASLEEP)
            return
        if now - self._last >= self.sleep_after:
            self._set(ASLEEP)
