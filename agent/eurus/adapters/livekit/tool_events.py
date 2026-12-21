"""Eurus' tool calls to the clients' chat, on the text-stream topic `eurus/tool`: one event when
a call starts and one with its full output when it ends, so the chat shows the media a tool
returns (images, audio, video). Each finished call is also saved in the conversation
(`context_files.tool`), so reopening it shows them again. Contract: docs/tool-events.md."""

from __future__ import annotations

import json

from loguru import logger

from eurus.application import context_files

TOPIC = "eurus/tool"
MAX_OUTPUT = 4_000_000  # chars: a few base64 images; beyond that the chat gets the head only


def register(room, runtime) -> None:
    session, state = runtime.session, runtime.state

    def send(event: dict) -> None:
        if state.discard_events:
            return
        text = json.dumps({"kind": "tool_call", "toolKind": "other", **event}, ensure_ascii=False)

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
            args, text = arguments(call.arguments), output.output or ""
            send(
                {
                    "toolCallId": call.call_id,
                    "title": call.name,
                    "status": status,
                    "rawInput": args,
                    "content": text[:MAX_OUTPUT],
                }
            )
            if not state.discard_events:
                context_files.tool(call.call_id, call.name, args, status, text)

    session.on("tool_execution_updated")(on_update)
    session.on("function_tools_executed")(on_executed)
