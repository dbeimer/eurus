"""How long the user has been at it without a real break (manifiesto 5.5, "cuidar la salud").

Pure state with an injected clock. A signal is anything that shows the user is there: a turn
heard, a change of the program in front. A gap of `REST` seconds without one is a break.
"""

from __future__ import annotations

import time
from collections.abc import Callable

REST = 30 * 60


class Stretch:
    def __init__(self, after: float, clock: Callable[[], float] = time.monotonic) -> None:
        self.after, self.clock = after, clock  # seconds in a row before one nudge; 0 = never
        self._start = self._last = clock()

    def seen(self) -> None:
        now = self.clock()
        if now - self._last >= REST:
            self._start = now  # they were away: a new stretch
        self._last = now

    def due(self) -> float | None:
        """Hours in a row, once per stretch of `after`: said once, and not again until as long
        has gone by. None while there is nothing to say or the user is away."""
        now = self.clock()
        # ponytail: reading for two hours without a word or a change of app looks like a break;
        # macOS idle time from the desktop app would tell them apart.
        if not self.after or now - self._last >= REST or now - self._start < self.after:
            return None
        hours, self._start = (now - self._start) / 3600, now
        return hours
