"""Incremental terminal decoding and mode-aware keyboard dispatch."""

from __future__ import annotations

import asyncio
import codecs
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from eurus.presentation.console.view import ConsoleView


class KeyDecoder:
    def __init__(self) -> None:
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.pending = ""
        self.pasting = False

    def feed(self, data: bytes) -> list[str]:
        self.pending += self.decoder.decode(data)
        keys = []
        while self.pending:
            if self.pending.startswith("\x1b"):
                if self.pending == "\x1b" or self.pending == "\x1b[":
                    break
                if self.pending.startswith("\x1b["):
                    end = next(
                        (i for i, c in enumerate(self.pending[2:], 2) if "@" <= c <= "~"), None
                    )
                    if end is None:
                        break
                    sequence = self.pending[: end + 1]
                    self.pending = self.pending[end + 1 :]
                    if sequence == "\x1b[200~":
                        self.pasting = True
                    elif sequence == "\x1b[201~":
                        self.pasting = False
                    elif not self.pasting:
                        keys.append(
                            {
                                "\x1b[A": "UP",
                                "\x1b[B": "DOWN",
                                "\x1b[5~": "PAGEUP",
                                "\x1b[6~": "PAGEDOWN",
                            }.get(sequence, "IGNORE")
                        )
                    continue
                keys.append("\x1b")
                self.pending = self.pending[1:]
                continue
            char, self.pending = self.pending[0], self.pending[1:]
            if self.pasting:
                if char in "\r\n\t":
                    keys.append(" ")
                elif char.isprintable():
                    keys.append(char)
            else:
                keys.append(char)
        return keys

    def flush_escape(self) -> list[str]:
        if self.pending == "\x1b":
            self.pending = ""
            return ["\x1b"]
        return []


def handle_key(
    key: str,
    view: ConsoleView,
    stopped: asyncio.Event,
    controls: dict,
) -> None:
    view.sync_conversation()
    controller = controls.get("interaction")
    text = view.model.interaction_mode == "text"
    if key == "\x03" or (not text and key in ("q", "\x04")):
        stopped.set()
    elif key == "\x0e" or (not text and key == "c"):
        if controller is not None:
            if controller.launch("reset"):
                view.show_logs = False
        else:
            view.preparing_notice = "La sesión se está preparando."
    elif key == "\t":
        if controller is not None:
            controller.launch("toggle")
        else:
            view.preparing_notice = "La sesión se está preparando."
    elif key == "\x0c" or (not text and key == "l"):
        view.show_logs = not view.show_logs
        if view.show_logs:
            view.logs.open()
    elif key == "\x1b":
        view.show_logs = False
    elif key == "\x18" or (not text and key == "i"):
        if controller is not None and not view.model.transitioning:
            # Use the run loop's tracked task set so exit cancels this too.
            controls["spawn"](controller.interrupt())
    elif view.show_logs and view.logs.handle_key({"UP": "k", "DOWN": "j"}.get(key, key)):
        pass
    elif text and not view.show_logs:
        if key == "PAGEUP":
            view.offset = min(view.offset + 5, view.history_lines)
        elif key == "PAGEDOWN":
            view.offset = max(0, view.offset - 5)
        elif key in ("\r", "\n"):
            if controller is not None:
                if controller.submit(view.draft):
                    view.draft = ""
        elif key in ("\x7f", "\b"):
            view.draft = view.draft[:-1]
        elif key.isprintable() and key not in ("IGNORE", "UP", "DOWN"):
            view.draft += key
    elif not text and key == "m" and controller is not None:
        controller.toggle_mute()
    elif key in ("k", "UP"):
        view.offset = min(view.offset + 3, view.history_lines)
    elif key in ("j", "DOWN"):
        view.offset = max(0, view.offset - 3)
