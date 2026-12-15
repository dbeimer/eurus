"""The end of a command Eurus left running in a terminal, as a notice of the source `terminal`
(docs/terminal.md). The host watches the command and broadcasts `done`; only commands launched
by Eurus's `terminal` tool announce themselves, never what the user types by hand."""

from __future__ import annotations

from eurus.adapters.livekit.proactive import TextSource, queue_for
from eurus.application.mailbox import Drop, Keep, Merge
from eurus.application.proactive import Entry
from eurus.tools import terminal_tool
from eurus.tools.recall_tool import offload

SOURCE = "terminal"
TOPIC_CAP = 60
TEXT_CAP = 1000


class TerminalSource(TextSource):
    """Same instruction and format as any source; the terminal is the subject, the command the
    topic."""

    def merge(self, old: Entry, new: Entry) -> Merge:
        """A command's end makes obsolete its «still running»."""
        if new.kind == "command_done" and old.kind == "command_running":
            return Merge(new, obsolete=True)
        return super().merge(old, new)

    def contradicts(self, playing: Entry, new: Entry) -> bool:
        return new.kind == "command_done" and playing.kind == "command_running"

    async def check(self, entry: Entry):
        """Drop what the user already heard: Eurus read the terminal after the command ended,
        or a «still running» for a command that is done."""
        command_id = str(entry.origin[1])
        if entry.kind == "command_done" and command_id in terminal_tool.seen:
            return Drop()
        return Keep()

    def topic(self, entry: Entry) -> str | None:
        command = " ".join(str((entry.data or {}).get("command", "")).split())
        return (command[:TOPIC_CAP].rstrip() + "…" if len(command) > TOPIC_CAP else command) or None

    def name(self, entry: Entry) -> str | None:
        return f"terminal {entry.subject}"

    def open_subjects(self) -> set:
        return {info["terminal"] for info in terminal_tool.launched.values()}


def register(runtime, client) -> None:
    """Wire the host's `done` events into the runtime's queue, and the tool's focus touches."""
    queue = queue_for(runtime)
    queue.sources[SOURCE] = TerminalSource(runtime)
    terminal_tool.touch = queue.touch

    def done(msg: dict) -> None:
        command_id = str(msg.get("command_id") or "")
        info = terminal_tool.launched.get(command_id)
        if info is None:  # typed by the user, or by another call's Eurus
            return
        tid = str(msg.get("id") or info["terminal"])
        text = offload(str(msg.get("output") or "").strip(), limit=TEXT_CAP) or "(no output)"
        entry = Entry(
            SOURCE,
            "command_done",
            (tid, command_id),
            text,
            subject=tid,
            origin=(tid, command_id),
            data={"command": info["command"]},
        )
        runtime._spawn(queue.post(entry))

    client.on_done.append(done)
