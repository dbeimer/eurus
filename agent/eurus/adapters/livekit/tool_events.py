"""Eurus' tool calls to the clients' chat, on the text-stream topic `eurus/tool`: one event when
a call starts and one with its full output when it ends, so the chat shows the media a tool
returns (images, audio, video). Each finished call is also saved in the conversation
(`context_files.tool`), so reopening it shows them again. Contract: docs/tool-events.md."""

from __future__ import annotations

import json
import re
import time
import uuid

from loguru import logger

from eurus.application import context_files

TOPIC = "eurus/tool"
MAX_OUTPUT = 4_000_000  # chars: a few base64 images; beyond that the chat gets the head only


# What the model reads of a call held for the user's approval (`action_approval.NEEDS_APPROVAL`).
HELD = re.compile(r"needs_approval \(request_id (\w+)\)")
# The numbers of an `eurus-sources` block, one by line or by commas, maybe with a heading.
REF = re.compile(r"n\d+(?:#(?:(?!,\s*n\d)[^\n])+)?")


def register(room, runtime) -> None:
    session, state = runtime.session, runtime.state

    def send(event: dict) -> None:
        if state.discard_events:
            return
        # `sentAt`: the client reports back how long each event took to arrive (`clientTiming`).
        stamped = {"kind": "tool_call", "toolKind": "other", **event, "sentAt": time.time() * 1000}
        text = json.dumps(stamped, ensure_ascii=False)

        async def go() -> None:
            try:
                await room.local_participant.send_text(text, topic=TOPIC)
            except Exception as exc:  # the chat misses one card; the tool itself is unaffected
                logger.debug("Tool event not sent | {!r}", exc)

        runtime._spawn(go())

    def arguments(raw: str | None):
        try:
            return json.loads(raw or "{}")
        except ValueError:
            return raw

    held: dict[str, list] = {}  # approval's request id → the calls that wait for it
    latest: dict[
        str, tuple[str, str]
    ] = {}  # and what happened to it: it may be before the call ends

    def show(call, status: str, text: str) -> None:
        args = arguments(call.arguments)
        send(
            {
                "toolCallId": call.call_id,
                "title": call.name,
                "status": status,
                "rawInput": args,
                "content": text[:MAX_OUTPUT],
            }
        )
        # Reopened, a call left waiting is already shown as not approved.
        if not state.discard_events and status not in ("in_progress", "cancelled"):
            context_files.tool(call.call_id, call.name, args, status, text)

    def attach(call_id: str, title: str, found) -> None:
        """Data that hangs from a reply. Not a tool call, but it travels and is saved as one:
        reopened, it comes back."""
        content = json.dumps(found, ensure_ascii=False)
        send({"toolCallId": call_id, "title": title, "status": "completed", "content": content})
        context_files.tool(call_id, title, {}, "completed", content)

    def on_sources(block: str) -> None:
        if state.discard_events:
            return
        found = runtime.agent.notes.sources(REF.findall(block))
        if found:
            attach(f"sources_{uuid.uuid4().hex}", "sources", found)

    def on_routine(run: dict) -> None:
        if not state.discard_events:
            attach(f"routine_{run['id']}_{run['at']}", "routine", run)

    if agent := getattr(runtime, "agent", None):
        agent.on_sources, agent.on_routine = on_sources, on_routine

    def on_approval(request_id: str, status: str, text: str) -> None:
        latest[request_id] = status, text
        for call in held.get(request_id, ()):
            show(call, status, text)

    approvals = getattr(getattr(runtime, "mcp", None), "approvals", None)
    if approvals is not None:
        approvals.on_status = on_approval

    def on_update(event) -> None:
        update = event.update
        if update.type == "tool_call_started":
            call = update.function_call
            send(
                {
                    "toolCallId": call.call_id,
                    "title": call.name,
                    "status": "in_progress",
                    "rawInput": arguments(call.arguments),
                }
            )

    def on_executed(event) -> None:
        for call, output in zip(event.function_calls, event.function_call_outputs):
            if output is None:
                continue
            status = "failed" if output.is_error else "completed"
            text = output.output or ""
            if output.is_error and (waits := HELD.match(text)):
                held.setdefault(waits[1], []).append(call)
                status, text = latest.get(waits[1], ("needs_approval", ""))
            show(call, status, text)

    session.on("tool_execution_updated")(on_update)
    session.on("function_tools_executed")(on_executed)
