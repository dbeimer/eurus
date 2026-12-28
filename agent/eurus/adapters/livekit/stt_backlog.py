"""Batch STT behind VAD that never lets a backlog delay the reply (docs/wake-word.md).

LiveKit's `stt.StreamAdapter` transcribes VAD phrases one after another, so asleep chatter
piles up and the phrase naming Eurus waits behind it. Here the client's state decides:
awake, every phrase in order; asleep or muted, only the newest one. Muting closes the phrase
in progress (`close_phrase`): it is transcribed and sent as the only audio, the older backlog is
dropped, and nothing more comes in while the microphone is locked.

With several clients connected at once (desktop and iPhone, one room each), only the one
holding the floor is transcribed: the last to connect or open its microphone takes it.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
import weakref
from collections import deque
from collections.abc import Callable
from pathlib import Path

from livekit import rtc
from livekit.agents import stt, utils
from livekit.agents.stt.stream_adapter import StreamAdapterWrapper
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS, NOT_GIVEN
from livekit.agents.vad import VADEventType

from eurus.adapters.observability.logging import logger

ALL, LATEST, NONE = "all", "latest", "none"


def mic_muted(participant: rtc.RemoteParticipant) -> bool:
    """No unmuted microphone published: the client locked it (or never opened it)."""
    return not any(
        pub.source == rtc.TrackSource.SOURCE_MICROPHONE and not pub.muted
        for pub in participant.track_publications.values()
    )


# ponytail: one file shared by every room's worker process; a lock-free last-writer-wins is
# enough for one user switching devices by hand.
FLOOR = Path("~/.eurus/listener").expanduser()


def floor_holder() -> str | None:
    try:
        return FLOOR.read_text(encoding="utf-8").strip() or None
    except FileNotFoundError:
        return None


def claim_floor(room: str) -> None:
    """This room's client listens from now on; the other rooms stop transcribing."""
    if floor_holder() != room:
        FLOOR.parent.mkdir(parents=True, exist_ok=True)
        FLOOR.write_text(room, encoding="utf-8")
        logger.info("STT | el turno de escucha pasa a {}", room)


def release_floor(room: str) -> None:
    """The room closed: nobody holds the floor, so any other client is heard again."""
    if floor_holder() == room:
        FLOOR.unlink(missing_ok=True)


def backlog_policy(
    participant: rtc.RemoteParticipant,
    wake=None,
    room: str | None = None,
    attending: Callable[[], bool] = lambda: False,
) -> Callable[[], str]:
    """Another client holding the floor drops everything, asleep or muted keeps the newest
    phrase, awake (or `attending`: an outside agent has the voice) keeps them all."""

    def policy() -> str:
        holder = floor_holder()
        if room and holder and holder != room:
            return NONE
        if mic_muted(participant) or (wake is not None and not wake.awake and not attending()):
            return LATEST
        return ALL

    return policy


class BacklogSTT(stt.StreamAdapter):
    def __init__(self, *, stt: stt.STT, vad) -> None:
        super().__init__(stt=stt, vad=vad)
        self.policy: Callable[[], str] = lambda: ALL  # set once the user joins
        self._streams: weakref.WeakSet[_BacklogStream] = weakref.WeakSet()

    async def aclose(self) -> None:
        await super().aclose()
        await self._stt.aclose()  # StreamAdapter only unhooks the wrapped STT, never closes it

    def stream(self, *, language=NOT_GIVEN, conn_options=DEFAULT_API_CONNECT_OPTIONS):
        stream = _BacklogStream(
            self,
            vad=self._vad,
            wrapped_stt=self._stt,
            language=language,
            conn_options=conn_options,
        )
        self._streams.add(stream)
        return stream

    def close_phrase(self) -> None:
        """The microphone was muted: no more frames come, so the VAD would never see the end
        of the phrase being said. Silence closes it and it is transcribed as usual."""
        for stream in list(self._streams):
            stream.close_phrase()


class _BacklogStream(StreamAdapterWrapper):
    CLOSING_SILENCE = 1.0  # seconds; above the VAD's min_silence_duration (0.45 s by default)

    def close_phrase(self) -> None:
        """Behind the frames already queued, so the phrase ends where the audio ended."""
        if not self._pushed_sr:  # no audio yet: nothing to close
            return
        frame = utils.audio.silence_frame(0.2, self._pushed_sr)
        for _ in range(round(self.CLOSING_SILENCE / 0.2)):
            with contextlib.suppress(RuntimeError):  # the stream already closed
                self.push_frame(frame)

    async def _run(self) -> None:
        vad_stream = self._vad.stream()
        pending: deque = deque()  # (VAD event, speech end time measured when it arrived)
        arrived = asyncio.Event()
        closed = False

        async def forward_input() -> None:
            async for item in self._input_ch:
                if isinstance(item, self._FlushSentinel):
                    vad_stream.flush()
                else:
                    vad_stream.push_frame(item)
            vad_stream.end_input()

        async def collect() -> None:
            nonlocal closed
            async for event in vad_stream:
                end = time.time() - event.silence_duration - event.inference_duration
                pending.append((event, end))
                arrived.set()
            closed = True
            arrived.set()

        async def recognize() -> None:
            while pending or not closed:
                if not pending:
                    arrived.clear()
                    await arrived.wait()
                    continue
                event, speech_end_time = pending.popleft()
                if event.type == VADEventType.START_OF_SPEECH:
                    self._event_ch.send_nowait(stt.SpeechEvent(stt.SpeechEventType.START_OF_SPEECH))
                    continue
                if event.type != VADEventType.END_OF_SPEECH:
                    continue
                self._event_ch.send_nowait(
                    stt.SpeechEvent(
                        type=stt.SpeechEventType.END_OF_SPEECH, speech_end_time=speech_end_time
                    )
                )
                policy = self._stt.policy()
                newer = any(e.type == VADEventType.END_OF_SPEECH for e, _ in pending)
                if policy == NONE or (policy == LATEST and newer):
                    logger.debug("STT | frase descartada sin transcribir | policy={}", policy)
                    continue
                result = await self._wrapped_stt.recognize(
                    buffer=utils.merge_frames(event.frames),
                    language=self._language,
                    conn_options=self._wrapped_stt_conn_options,
                )
                self._mark_provider_progress()
                if self._stt.policy() == NONE:  # another client took the floor meanwhile
                    continue
                if not result.alternatives or not result.alternatives[0].text:
                    continue
                self._event_ch.send_nowait(
                    stt.SpeechEvent(
                        type=stt.SpeechEventType.FINAL_TRANSCRIPT,
                        alternatives=[result.alternatives[0]],
                        speech_end_time=result.speech_end_time or speech_end_time,
                    )
                )

        tasks = [
            asyncio.create_task(forward_input(), name="forward_input"),
            asyncio.create_task(collect(), name="collect"),
            asyncio.create_task(recognize(), name="recognize"),
        ]
        try:
            await asyncio.gather(*tasks)
        finally:
            await utils.aio.cancel_and_wait(*tasks)
            await vad_stream.aclose()
