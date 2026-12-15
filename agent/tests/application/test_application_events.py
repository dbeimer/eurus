import asyncio
import subprocess
import sys

import pytest

from eurus.application.events import EventBus, EventContext, emit
from eurus.application.state import ConversationState


def test_application_import_does_not_load_sdk_or_presentation():
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import importlib.abc
import sys
class Guard(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        blocked = ('livekit', 'rich', 'sounddevice', 'eurus.adapters', 'eurus.presentation')
        if fullname.startswith(blocked):
            raise AssertionError(fullname)
sys.meta_path.insert(0, Guard())
from eurus.application.conversation import InteractionController
from eurus.application.state import ConversationState
state = ConversationState()
assert not hasattr(state, 'draft') and not hasattr(state, 'notice')
""",
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.asyncio
async def test_event_queues_are_bounded_and_report_loss():
    bus = EventBus("session", capacity=2)
    for i in range(20):
        await bus.emit("TOOL_RESULT", {"i": i})
    assert not bus._subscriptions
    subscription = bus.subscribe()
    for i in range(5):
        await bus.emit("TOOL_RESULT", {"i": i})
    assert subscription.queue.qsize() == 2
    assert (await subscription.get()).payload == {"count": 3}
    assert (await subscription.get()).payload == {"i": 3}
    await bus.aclose()
    assert not bus._subscriptions and subscription.queue.empty()


@pytest.mark.asyncio
async def test_slow_listener_does_not_block_others_or_close():
    bus = EventBus("session", capacity=2)
    reached = asyncio.Event()

    async def stalled(event):
        await asyncio.Event().wait()

    async def fast(event):
        reached.set()

    slow = bus.subscribe(stalled)
    bus.subscribe(fast)
    await bus.emit("TOOL_RESULT", {})
    await asyncio.wait_for(reached.wait(), 1)
    await asyncio.wait_for(bus.aclose(), 1)
    assert slow.task.done()


@pytest.mark.asyncio
async def test_tool_context_isolated_across_sessions_and_reset():
    first, second = ConversationState(), ConversationState()
    one, two = EventBus(first.session_id), EventBus(second.session_id)
    one.subscribe(first.on_event)
    received = asyncio.Event()

    async def receive(event):
        await second.on_event(event)
        received.set()

    two.subscribe(receive)
    ready, release = asyncio.Event(), asyncio.Event()

    async def old_tool():
        with EventContext(one, first.conversation_id).bind():
            ready.set()
            await release.wait()
            await emit("TOOL_RESULT", {"result": "old"})

    task = asyncio.create_task(old_tool())
    await ready.wait()
    first.clear_conversation()
    with EventContext(two, second.conversation_id).bind():
        await emit("TOOL_RESULT", {"result": "second"})
    release.set()
    await task
    await asyncio.sleep(0)
    assert not first.activity
    await asyncio.wait_for(received.wait(), 1)
    assert second.activity[-1].payload == {"result": "second"}
    await emit("TOOL_RESULT", {"result": "unscoped"})
    await asyncio.sleep(0)
    assert len(second.activity) == 1
    await one.aclose()
    await two.aclose()
