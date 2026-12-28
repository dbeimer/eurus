"""Eurus' voice with a paused session: who answered, the cap and the queue."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from eurus.adapters.livekit.acp_rpc import AcpVoice
from tests.adapters.livekit.test_acp_rpc import make_room, make_runtime

pytestmark = pytest.mark.asyncio


def request(rid="q-1", kind="choice", session="s1"):
    card = {"kind": kind, "title": "¿Formato?", "options": [{"id": "iso", "label": "ISO"}]}
    return {"id": rid, "session": session, "kind": "question", "card": card,
            "userOnly": kind == "plan"}  # fmt: skip


async def voice_with(*requests):
    runtime, callbacks = make_runtime()
    runtime.agent.base_tools = []
    core = SimpleNamespace(call=AsyncMock(return_value={"ok": True}), listeners=[], on_connect=[])
    voice = AcpVoice(make_room(), runtime, core=core)
    for r in requests:
        await voice._on_core_event({"ev": "request", "request": r})
    return voice, core, runtime


async def answer(voice, **args) -> dict:
    return json.loads(await voice.questions._answer_tool(args))


async def test_who_answered_is_decided_by_the_users_turns():
    voice, core, _ = await voice_with(request())
    assert (await answer(voice, option="iso"))["code"] == "source_required"
    assert await answer(voice, option="iso", source="la spec") == {"ok": True, "by": "eurus"}
    assert core.call.await_args.kwargs["by"] == "eurus"
    assert (await answer(voice, question_id="q-1", option="iso"))["code"] == "already_answered"
    await voice._on_core_event({"ev": "request", "request": request("q-2")})
    voice._user_turn()
    assert await answer(voice, option="iso", text="ese") == {"ok": True, "by": "user"}


async def test_approvals_are_the_users_and_eurus_has_a_cap():
    voice, core, _ = await voice_with(request(kind="plan"))
    assert (await answer(voice, option="iso", source="x"))["code"] == "user_only"
    core.call.assert_not_awaited()
    voice._user_turn()
    assert (await answer(voice, option="iso"))["by"] == "user"
    voice.auto_replies["s1"] = voice.agents_cfg["auto_reply_limit"]
    await voice._on_core_event({"ev": "request", "request": request("q-2")})
    assert (await answer(voice, option="iso", source="x"))["code"] == "auto_reply_limit"


async def test_listing_ambiguity_and_the_tool_appears_with_the_first_question():
    voice, _, runtime = await voice_with(request("q-1"), request("q-2", session="s2"))
    assert runtime.agent.base_tools == [voice.questions.tool]
    assert [q["question_id"] for q in (await answer(voice))["questions"]] == ["q-1", "q-2"]
    assert (await answer(voice, option="iso", source="x"))["code"] == "which"


async def test_once_said_it_stops_holding_the_notices_and_stays_open():
    voice, _, runtime = await voice_with(request())
    pending = voice.questions.open["q-1"]
    assert voice.queue._blocked()
    assert await voice.ask(voice.queue.find("acp", "q-1"))
    assert "¿Formato?" in runtime.session.generate_reply.call_args.kwargs["instructions"]
    voice.questions.said()
    assert not voice.queue._blocked() and voice.questions.open.open("q-1") is pending
    await voice._on_core_event({"ev": "resolved", "request": "q-1"})
    assert not voice.questions.open
    voice.queue.task and voice.queue.task.cancel()
