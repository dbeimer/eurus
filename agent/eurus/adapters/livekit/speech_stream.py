"""Text an agent is still writing, spoken as it grows (docs/external-voice.md, code-agents.md)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterable, AsyncIterator, Callable
from contextvars import ContextVar

from eurus.application.tasks import mark_in, may_be_mark

IDLE = 15.0  # seconds a message may go without new text before its speech closes

# Set in the speech tasks of an agent that is not Eurus: `transcription_node` publishes no text for
# them, so no client shows it as something Eurus said. LiveKit's speech task copies it on `say`.
unwritten: ContextVar[bool] = ContextVar("agent_speech", default=False)


def say_unwritten(session, text):
    """Speaks an agent's words: heard, never in Eurus' transcript nor in its model's history."""
    token = unwritten.set(True)
    try:
        return session.say(text, add_to_chat_ctx=False)
    finally:
        unwritten.reset(token)


class SpeechStream:
    """One message being written: the TTS reads it while it grows."""

    def __init__(self, text: str = "") -> None:
        self.chunks: asyncio.Queue[str | None] = asyncio.Queue()
        self.closed = False
        if text:
            self.push(text)

    def push(self, text: str) -> None:
        self.chunks.put_nowait(text)

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self.chunks.put_nowait(None)

    async def read(self) -> AsyncIterator[str]:
        while True:
            try:
                chunk = await asyncio.wait_for(self.chunks.get(), IDLE)
            except TimeoutError:  # the agent died mid-message: do not hold the voice for ever
                self.closed = True
                return
            if chunk is None:
                return
            yield chunk


CARD, SOURCES = "```eurus-card", "```eurus-sources"


def without_cards(text: AsyncIterable[str]) -> AsyncIterator[str]:
    """A transform of what Eurus says that drops its `eurus-card` and `eurus-sources` blocks, and
    nothing else: before the SDK's markdown filter, which would take the fences away and leave the
    JSON to be read."""
    return _without(text, (CARD, SOURCES))


def without_sources(text: AsyncIterable[str], found: Callable[[str], None]) -> AsyncIterator[str]:
    """For the chat, which draws the cards: drops the `eurus-sources` blocks and hands what each
    holds to `found`."""
    return _without(text, (SOURCES,), found)


async def _without(
    text: AsyncIterable[str],
    openings: tuple[str, ...],
    found: Callable[[str], None] | None = None,
) -> AsyncIterator[str]:
    start, passing, inside, held = "", False, "", []  # `inside`: the opening of the block

    def closed() -> None:
        if inside == SOURCES and found:
            found("".join(held))
        held.clear()

    async for chunk in text:
        for piece in chunk.splitlines(keepends=True):
            if piece == chunk:
                piece = chunk  # as it came: a `TimedString` keeps its times
            ended = piece.endswith("\n")
            if passing:
                yield piece
            else:
                start += piece
                bare = start.lstrip()
                if inside:
                    if ended:
                        if bare.startswith("```"):
                            closed()
                            inside = ""
                        else:
                            held.append(start)
                        start = ""
                elif opening := next((o for o in openings if bare.startswith(o)), ""):
                    if ended:
                        inside, start = opening, ""
                elif ended or not any(o.startswith(bare) for o in openings):
                    yield start
                    start, passing = "", True
            if ended:
                passing = False
    if inside:  # never closed: what it held still counts
        held.append(start)
        closed()
    elif start and not start.lstrip().startswith(("```", *openings)):
        yield start


class Speakable:
    """Takes code blocks, tables and the marks of a task's criteria out of text that comes in
    pieces of any size; the SDK already strips the inline markdown."""

    def __init__(self) -> None:
        self.fence = False
        self.new_line()

    def new_line(self) -> None:
        self.start = ""  # of a line whose kind is not known yet
        self.speak: bool | None = None  # this line is spoken; None = not known yet

    def feed(self, text: str) -> str:
        out = []
        for piece in text.splitlines(keepends=True):
            if self.speak is None:
                self.start += piece
                bare = self.start.strip()
                ended = self.start.endswith(("\n", "\r"))
                if bare.startswith("```"):
                    self.fence, self.speak = not self.fence, False
                elif bare and not ended and may_be_mark(bare):
                    pass
                elif bare.strip("`") or (bare and ended):
                    shown = not bare.startswith("|") and mark_in(bare) is None
                    self.speak = shown and not self.fence
                    piece = self.start
                elif ended:  # blank
                    self.speak = False
            if self.speak:
                out.append(piece)
            if piece.endswith(("\n", "\r")):
                self.new_line()
        return "".join(out)
