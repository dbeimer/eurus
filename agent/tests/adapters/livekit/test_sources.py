"""The `eurus-sources` block of a reply: neither spoken nor written, sent and saved as an event."""

import asyncio
import json
from types import SimpleNamespace as NS

import pytest

from eurus.adapters.livekit import tool_events
from eurus.adapters.livekit.speech_stream import without_cards, without_sources

CARD = '```eurus-card\n{"kind": "info"}\n```\n'
SAID = f"Está en el puerto 80.\n{CARD}```py\nx = 1\n```\n```eurus-sources\nn2, n7#Redes\n```\n"


async def _through(filtered, text, size):
    async def said():
        for i in range(0, len(text), size):
            yield text[i : i + size]

    return "".join([kept async for kept in filtered(said())])


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [1, 3, 7, 1000])
async def test_the_block_is_taken_out_and_handed_over_and_cards_stay_in_the_chat(size):
    found: list[str] = []
    chat = await _through(lambda t: without_sources(t, found.append), SAID, size)
    assert chat == SAID.partition("```eurus-sources")[0] and CARD in chat
    assert found == ["n2, n7#Redes\n"]
    spoken = await _through(without_cards, SAID, size)
    assert "eurus" not in spoken and "n2" not in spoken and "```py\nx = 1\n```" in spoken


@pytest.mark.asyncio
async def test_a_block_left_open_counts():
    found: list[str] = []
    text = "Sí.\n```eurus-sources\nn4"
    assert await _through(lambda t: without_sources(t, found.append), text, 2) == "Sí.\n"
    assert found == ["n4"]


@pytest.mark.asyncio
async def test_the_sources_go_out_and_are_saved(monkeypatch):
    sent, saved, tasks, asked = [], [], [], []

    class Participant:
        async def send_text(self, text, *, topic):
            sent.append((topic, json.loads(text)))

    def sources(refs):
        asked.append(refs)
        return [{"note": "Redes", "heading": "", "text": "80", "link": ""}] if refs else []

    monkeypatch.setattr(tool_events.context_files, "tool", lambda *a: saved.append(a))
    agent = NS(notes=NS(sources=sources), on_sources=None)
    runtime = NS(
        session=NS(on=lambda name: lambda fn: None),
        state=NS(discard_events=False),
        agent=agent,
        _spawn=lambda c: tasks.append(asyncio.ensure_future(c)),
    )
    tool_events.register(NS(local_participant=Participant()), runtime)
    agent.on_sources("n2, n7#Redes, puertos\nn3 n4\n")
    agent.on_sources("ninguna\n")  # nothing cited: no event
    run = {"id": "correo", "at": "2027-01-01T09:00:00", "session": "c1"}
    agent.on_routine(run)
    await asyncio.gather(*tasks)

    assert asked[0] == ["n2", "n7#Redes, puertos", "n3", "n4"]
    (topic, event), (_, routine) = sent
    assert routine["toolCallId"] == "routine_correo_2027-01-01T09:00:00"
    assert routine["title"] == "routine" and json.loads(routine["content"]) == run
    assert topic == "eurus/tool" and event["title"] == "sources" and event["status"] == "completed"
    assert json.loads(event["content"])[0]["note"] == "Redes"
    (call_id, name, args, status, output), (kept, *_) = saved
    assert kept == routine["toolCallId"]
    assert (call_id, name, args, status, output) == (
        event["toolCallId"],
        "sources",
        {},
        "completed",
        event["content"],
    )
