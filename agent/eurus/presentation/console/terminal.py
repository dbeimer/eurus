"""Terminal lifetime and key decoding; only imported by the console adapter."""

import asyncio
import contextlib
import os
import sys
import termios
import tty

from eurus.presentation.console.input import KeyDecoder


@contextlib.contextmanager
def keyboard(queue: asyncio.Queue[str]):
    """Read shortcuts without blocking audio; always restore the terminal."""
    fd = sys.stdin.fileno()
    previous = termios.tcgetattr(fd)
    loop = asyncio.get_running_loop()

    decoder = KeyDecoder()
    escape_timer = None

    def flush_escape():
        for key in decoder.flush_escape():
            queue.put_nowait(key)

    def read_keys() -> None:
        nonlocal escape_timer
        if escape_timer is not None:
            escape_timer.cancel()
        data = os.read(fd, 32)
        if not data:
            loop.remove_reader(fd)
            queue.put_nowait("\x03")
        else:
            for key in decoder.feed(data):
                queue.put_nowait(key)
            escape_timer = loop.call_later(0.05, flush_escape)

    try:
        tty.setcbreak(fd)
        sys.stdout.write("\x1b[?2004h")
        sys.stdout.flush()
        loop.add_reader(fd, read_keys)
        yield
    finally:
        if escape_timer is not None:
            escape_timer.cancel()
        sys.stdout.write("\x1b[?2004l")
        sys.stdout.flush()
        loop.remove_reader(fd)
        termios.tcsetattr(fd, termios.TCSADRAIN, previous)
