"""Latest frame of the client's screen share, kept in memory for `look_at_screen`.

The session does not enable video input: nothing is attached to user turns. The agent
looks only when its tool is called, so an idle share costs no model tokens.
"""

import asyncio

from livekit import rtc

from eurus.adapters.observability.logging import logger


class ScreenWatch:
    def __init__(self, room, width: int = 1280) -> None:
        self.frame: rtc.VideoFrame | None = None
        self.width = width  # inference width for the attached image
        self._task: asyncio.Task | None = None
        room.on("track_subscribed", self._on_subscribed)
        room.on("track_unsubscribed", self._on_unsubscribed)

    def _on_subscribed(self, track, publication, participant) -> None:
        if publication.source != rtc.TrackSource.SOURCE_SCREENSHARE:
            return
        self.close()
        self._task = asyncio.create_task(self._watch(track))
        logger.info("Screen share subscribed | participant={}", participant.identity)

    def _on_unsubscribed(self, track, publication, participant) -> None:
        if publication.source == rtc.TrackSource.SOURCE_SCREENSHARE:
            self.close()
            logger.info("Screen share ended | participant={}", participant.identity)

    async def _watch(self, track) -> None:
        stream = rtc.VideoStream(track)
        try:
            async for event in stream:
                self.frame = event.frame  # ponytail: last frame wins, no buffering
        finally:
            await stream.aclose()
            self.frame = None

    def close(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self._task, self.frame = None, None
