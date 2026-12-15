import asyncio
import json
from types import SimpleNamespace as NS

import pytest

from eurus.adapters.livekit import tool_events


@pytest.mark.asyncio
async def test_tool_call_start_and_result_go_out_on_the_topic():
    handlers, sent, tasks = {}, [], []

    class Session:
        def on(self, name):
            return lambda fn: handlers.setdefault(name, fn)

    class Participant:
        async def send_text(self, text, *, topic):
            sent.append((topic, json.loads(text)))

    state = NS(discard_events=False)
    runtime = NS(
        session=Session(), state=state, _spawn=lambda c: tasks.append(asyncio.ensure_future(c))
    )
    tool_events.register(NS(local_participant=Participant()), runtime)

    call = NS(call_id="c1", name="gen_image", arguments='{"prompt": "gato"}')
    handlers["tool_execution_updated"](NS(update=NS(type="tool_call_started", function_call=call)))
    out = NS(output='{"url": "https://x/y.png"}', is_error=False)
    handlers["function_tools_executed"](NS(function_calls=[call], function_call_outputs=[out]))
    state.discard_events = True  # a reset: nothing more goes out
    handlers["function_tools_executed"](NS(function_calls=[call], function_call_outputs=[out]))
    await asyncio.gather(*tasks)

    assert [t for t, _ in sent] == ["eurus/tool", "eurus/tool"]
    start, end = (e for _, e in sent)
    assert start["status"] == "in_progress" and start["rawInput"] == {"prompt": "gato"}
    assert end["status"] == "completed" and end["content"] == out.output
    assert end["kind"] == "tool_call" and end["toolCallId"] == "c1"
