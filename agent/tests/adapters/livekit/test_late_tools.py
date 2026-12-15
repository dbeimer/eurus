import asyncio
import json
import time
from types import SimpleNamespace

import pytest
from livekit.agents.llm import FunctionCall, FunctionCallOutput

from eurus.adapters.livekit import late_tools
from eurus.application import proactive


class Session:
    def __init__(self):
        self.agent_state, self.user_state, self.current_speech = "listening", "listening", None
        self.replies = []

    def on(self, _name):
        return lambda fn: fn

    def generate_reply(self, **kwargs):
        self.replies.append(kwargs)
        done = asyncio.get_running_loop().create_future()
        done.set_result(None)
        return SimpleNamespace(wait_for_playout=lambda: done, interrupted=False)


def runtime():
    async def emit(*_, **__):
        pass

    bus = SimpleNamespace(emit=emit)
    stopped = asyncio.Event()
    return SimpleNamespace(
        session=Session(), bus=bus, state=SimpleNamespace(conversation_id=0), stopped=stopped
    )


def executed(name="web_search", output="Harry Kane ganó."):
    call = FunctionCall(call_id="c1", name=name, arguments="{}")
    out = FunctionCallOutput(call_id="c1", name=name, output=output, is_error=False)
    return SimpleNamespace(function_calls=[call], function_call_outputs=[out])


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(late_tools, "HOLD", 0.05)
    monkeypatch.setattr(proactive, "GRACE", 0.05)


@pytest.mark.asyncio
async def test_a_result_nobody_spoke_is_picked_up_when_eurus_is_free():
    rt = runtime()
    late_tools.track(rt, executed())
    await asyncio.sleep(0.4)
    assert len(rt.session.replies) == 1
    assert "web_search" in rt.session.replies[0]["instructions"]


@pytest.mark.asyncio
async def test_a_reply_that_starts_after_the_result_counts_as_delivered():
    rt = runtime()
    late_tools.track(rt, executed())
    await asyncio.sleep(0)
    late_tools.spoken(rt, SimpleNamespace(created_at=time.time()))
    await asyncio.sleep(0.4)
    assert rt.session.replies == []


@pytest.mark.asyncio
async def test_a_reply_that_started_before_the_result_does_not():
    rt = runtime()
    before = time.time() - 5  # "the search is still running", said while it ran
    late_tools.track(rt, executed())
    await asyncio.sleep(0)
    late_tools.spoken(rt, SimpleNamespace(created_at=before))
    await asyncio.sleep(0.4)
    assert len(rt.session.replies) == 1


@pytest.mark.asyncio
async def test_ack_only_results_never_wait():
    rt = runtime()
    late_tools.track(rt, executed("acp_send", json.dumps({"ok": True, "session": "s"})))
    await asyncio.sleep(0.4)
    assert rt.session.replies == []


@pytest.mark.asyncio
async def test_a_result_is_held_by_the_mailbox_with_the_call_as_its_origin():
    rt = runtime()
    late_tools.track(rt, executed())
    await asyncio.sleep(0)
    [entry] = rt.proactive.entries
    assert (entry.subject, entry.origin, entry.hold) == (late_tools.SOURCE, ("c1",), 0.05)
    assert not hasattr(late_tools.LateResults, "ready") or (
        late_tools.LateResults.ready is proactive.Source.ready
    )  # the hold is the mailbox's now, not the source's own
    await asyncio.sleep(0.4)
