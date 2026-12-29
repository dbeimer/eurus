import asyncio
from types import SimpleNamespace

import pytest
from livekit import rtc
from livekit.agents import stt
from livekit.agents.vad import VADEvent, VADEventType

from eurus.adapters.livekit.stt_backlog import ALL, LATEST, NONE, BacklogSTT


def _frame(tag: int) -> rtc.AudioFrame:
    return rtc.AudioFrame(
        data=bytes([tag, 0]) * 160, sample_rate=16000, num_channels=1, samples_per_channel=160
    )


def _end(tag: int) -> VADEvent:
    return VADEvent(
        type=VADEventType.END_OF_SPEECH,
        samples_index=0,
        timestamp=0,
        speech_duration=1,
        silence_duration=0,
        frames=[_frame(tag)],
    )


class FakeVADStream:
    """Every phrase is already waiting when the stream starts: a full backlog."""

    def __init__(self, events):
        self.events = list(events)

    def push_frame(self, frame): ...
    def flush(self): ...
    def end_input(self): ...
    async def aclose(self): ...

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self.events:
            raise StopAsyncIteration
        return self.events.pop(0)


class FakeVAD:
    def __init__(self, events):
        self.events = events

    def stream(self):
        return FakeVADStream(self.events)


class FakeSTT(stt.STT):
    def __init__(self):
        super().__init__(capabilities=stt.STTCapabilities(streaming=False, interim_results=False))
        self.heard = []

    async def _recognize_impl(self, buffer, *, language, conn_options):
        frame = rtc.combine_audio_frames(buffer)
        tag = bytes(frame.data)[0]
        self.heard.append(tag)
        await asyncio.sleep(0)
        return stt.SpeechEvent(
            type=stt.SpeechEventType.FINAL_TRANSCRIPT,
            alternatives=[stt.SpeechData(language="es", text=f"frase {tag}")],
        )


async def _transcribe(policy: str) -> tuple[list[int], list[str]]:
    inner = FakeSTT()
    adapter = BacklogSTT(stt=inner, vad=FakeVAD([_end(1), _end(2), _end(3)]))
    adapter.policy = lambda: policy
    stream = adapter.stream()
    stream.end_input()
    texts = [
        e.alternatives[0].text
        async for e in stream
        if e.type == stt.SpeechEventType.FINAL_TRANSCRIPT
    ]
    await stream.aclose()
    return inner.heard, texts


@pytest.mark.asyncio
@pytest.mark.parametrize(("policy", "heard"), [(ALL, [1, 2, 3]), (LATEST, [3]), (NONE, [])])
async def test_backlog_follows_the_policy(policy, heard):
    transcribed, texts = await _transcribe(policy)
    assert transcribed == heard
    assert texts == [f"frase {tag}" for tag in heard]


def test_only_the_client_holding_the_floor_is_heard(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from eurus.adapters.livekit import stt_backlog

    monkeypatch.setattr(stt_backlog, "FLOOR", tmp_path / "listener")
    mic = SimpleNamespace(source=rtc.TrackSource.SOURCE_MICROPHONE, muted=False)
    user = SimpleNamespace(track_publications={"mic": mic})
    desktop = stt_backlog.backlog_policy(user, room="desktop")
    phone = stt_backlog.backlog_policy(user, room="phone")

    assert desktop() == phone() == ALL  # nobody holds it yet
    stt_backlog.claim_floor("desktop")
    assert (desktop(), phone()) == (ALL, NONE)
    stt_backlog.claim_floor("phone")  # the iPhone opens its microphone
    assert (desktop(), phone()) == (NONE, ALL)
    stt_backlog.release_floor("desktop")  # not the holder: no effect
    assert phone() == ALL and desktop() == NONE
    stt_backlog.release_floor("phone")
    assert desktop() == ALL
    mic.muted = True
    assert desktop() == LATEST  # muted: the phrase in progress still goes, alone


class SpeechThenSilenceVAD:
    """Ends a phrase only after 0.8 s of silence, like the real VAD: muting stops the frames,
    so without the closing silence the phrase would never end."""

    def stream(self):
        return SpeechThenSilenceStream()


class SpeechThenSilenceStream(FakeVADStream):
    def __init__(self):
        super().__init__([])
        self.queue: asyncio.Queue = asyncio.Queue()
        self.speech: list[rtc.AudioFrame] = []
        self.silence = self.time = 0.0

    def push_frame(self, frame):
        self.time += frame.duration
        if any(bytes(frame.data)):
            self.speech.append(frame)
            self.silence = 0.0
            return
        self.silence += frame.duration
        if self.speech and self.silence >= 0.8:
            event = _end(bytes(self.speech[0].data)[0])
            event.timestamp = self.time
            self.queue.put_nowait(event)
            self.speech = []
        self.queue.put_nowait(
            VADEvent(
                type=VADEventType.INFERENCE_DONE,
                samples_index=0,
                timestamp=self.time,
                speech_duration=0,
                silence_duration=0,
            )
        )

    def end_input(self):
        self.queue.put_nowait(None)

    async def __anext__(self):
        event = await self.queue.get()
        if event is None:
            raise StopAsyncIteration
        return event


@pytest.mark.asyncio
async def test_muting_closes_the_phrase_in_progress_and_sends_it():
    inner = FakeSTT()
    adapter = BacklogSTT(stt=inner, vad=SpeechThenSilenceVAD())
    adapter.policy = lambda: LATEST  # muted
    stream = adapter.stream()
    stream.push_frame(_frame(7))  # what was being said when the microphone was locked
    await asyncio.sleep(0.05)
    adapter.close_phrase()

    async def first_final():
        async for e in stream:
            if e.type == stt.SpeechEventType.FINAL_TRANSCRIPT:
                return e.alternatives[0].text

    assert await asyncio.wait_for(first_final(), 2) == "frase 7"
    await stream.aclose()


@pytest.mark.asyncio
async def test_closing_the_backlog_closes_the_wrapped_stt():
    class Inner(stt.STT):
        closed = False

        def __init__(self):
            super().__init__(
                capabilities=stt.STTCapabilities(streaming=False, interim_results=False)
            )

        async def _recognize_impl(self, buffer, *, language, conn_options):
            raise NotImplementedError

        async def aclose(self):
            self.closed = True

    inner = Inner()
    await BacklogSTT(stt=inner, vad=SimpleNamespace()).aclose()
    assert inner.closed  # StreamAdapter alone would leave the model loaded


@pytest.mark.asyncio
async def test_talking_on_after_the_dictation_gives_two_phrases_and_only_one_dictated():
    adapter = BacklogSTT(stt=FakeSTT(), vad=SpeechThenSilenceVAD())
    stream = adapter.stream()
    stream.push_frame(_frame(1))
    adapter.end_dictation()  # no pause: the next word comes right after
    stream.push_frame(_frame(2))
    assert await adapter.dictated_tail(timeout=2) == ["frase 1"]
    adapter.close_phrase()
    stream.end_input()
    texts = [
        e.alternatives[0].text
        async for e in stream
        if e.type == stt.SpeechEventType.FINAL_TRANSCRIPT
    ]
    await stream.aclose()
    assert texts == ["frase 1", "frase 2"]
    assert adapter.for_eurus("frase 1 frase 2") == "frase 2"


def test_asleep_and_dictating_keeps_every_phrase(tmp_path, monkeypatch):
    from unittest.mock import Mock

    from eurus.adapters.livekit import stt_backlog
    from eurus.bootstrap.worker import _gate_backlog

    monkeypatch.setattr(stt_backlog, "FLOOR", tmp_path / "listener")
    mic = SimpleNamespace(source=rtc.TrackSource.SOURCE_MICROPHONE, muted=False)
    user = SimpleNamespace(identity="app", track_publications={"mic": mic})
    adapter = BacklogSTT(stt=FakeSTT(), vad=SimpleNamespace())
    agent = SimpleNamespace(dictation=False, external=None)
    runtime = SimpleNamespace(
        agent=agent,
        session=SimpleNamespace(stt=adapter),
        wake=SimpleNamespace(awake=False),
        _spawn=lambda coro: coro.close(),
    )
    room = SimpleNamespace(name="desktop", on=Mock())
    _gate_backlog(SimpleNamespace(room=room, add_shutdown_callback=Mock()), runtime, user)
    assert adapter.policy() == LATEST
    agent.dictation = True
    assert adapter.policy() == ALL
    mic.muted = True
    assert adapter.policy() == LATEST
