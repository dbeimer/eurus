import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from livekit import rtc

from eurus.adapters.livekit import screen as screen_module
from eurus.adapters.livekit.screen import ScreenWatch


class FakeStream:
    """Yields the frames it is given, then waits until closed like a live track would."""

    def __init__(self, track):
        self.frames = list(track.frames)
        self.closed = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.frames:
            return SimpleNamespace(frame=self.frames.pop(0))
        await asyncio.Event().wait()  # live track: nothing more yet

    async def aclose(self):
        self.closed = True


def room_and_handlers():
    handlers = {}
    room = SimpleNamespace(on=lambda name, cb: handlers.__setitem__(name, cb))
    return room, handlers


def publication(source):
    return SimpleNamespace(source=source)


@pytest.mark.asyncio
async def test_screen_watch_keeps_only_the_last_shared_frame(monkeypatch):
    monkeypatch.setattr(screen_module.rtc, "VideoStream", FakeStream)
    room, handlers = room_and_handlers()
    watch = ScreenWatch(room, width=640)
    who = SimpleNamespace(identity="desktop")
    camera = SimpleNamespace(frames=["cam"])
    handlers["track_subscribed"](camera, publication(rtc.TrackSource.SOURCE_CAMERA), who)
    await asyncio.sleep(0)
    assert watch.frame is None  # only screen share counts
    share = SimpleNamespace(frames=["f1", "f2"])
    handlers["track_subscribed"](share, publication(rtc.TrackSource.SOURCE_SCREENSHARE), who)
    await asyncio.sleep(0.01)
    assert watch.frame == "f2" and watch.width == 640
    handlers["track_unsubscribed"](share, publication(rtc.TrackSource.SOURCE_SCREENSHARE), who)
    await asyncio.sleep(0)
    assert watch.frame is None and watch._task is None


@pytest.mark.asyncio
async def test_look_at_screen_attaches_one_image_only_when_shared():
    from livekit.agents import llm

    from eurus.agent.agent import EurusVoiceAgent

    agent = EurusVoiceAgent()
    agent.update_chat_ctx = AsyncMock()
    context = Mock()
    assert "looking is off" in await agent.look_at_screen(context)  # the factory level is `app`
    agent.place_options["level"] = "content"
    assert "not shared" in await agent.look_at_screen(context)
    agent.update_chat_ctx.assert_not_awaited()

    frame = rtc.VideoFrame(2, 2, rtc.VideoBufferType.RGBA, b"\0" * 16)
    agent.screen = SimpleNamespace(frame=frame, width=800)
    assert "attached" in await agent.look_at_screen(context)
    ctx = agent.update_chat_ctx.call_args.args[0]
    images = [
        c
        for item in ctx.items
        if item.type == "message"
        for c in item.content
        if isinstance(c, llm.ImageContent)
    ]
    assert len(images) == 1 and images[0].inference_width == 800


def _images(ctx):
    from livekit.agents import llm

    return [
        c
        for item in ctx.items
        if item.type == "message"
        for c in item.content
        if isinstance(c, llm.ImageContent)
    ]


def _files(tmp_path):
    return {"roots": [str(tmp_path)], "max_file_mb": 20, "max_image_side": 100}


@pytest.mark.asyncio
async def test_look_at_screen_path_attaches_local_image_without_screen_share(tmp_path):
    from PIL import Image

    from eurus.agent.agent import EurusVoiceAgent

    Image.new("RGB", (400, 200), "red").save(tmp_path / "shot.png")
    agent = EurusVoiceAgent(files=_files(tmp_path))
    agent.update_chat_ctx = AsyncMock()
    assert agent.screen is None

    result = await agent.look_at_screen(Mock(), path=str(tmp_path / "shot.png"))

    assert "shot.png 400x200" in result and "downscaled" in result
    assert "base64" not in result
    images = _images(agent.update_chat_ctx.call_args.args[0])
    assert len(images) == 1 and images[0].image.startswith("data:image/jpeg;base64,")


@pytest.mark.asyncio
async def test_look_at_screen_path_rejects_unusable_files_without_attaching(tmp_path):
    from PIL import Image

    from eurus.agent.agent import EurusVoiceAgent

    outside = tmp_path / "outside"
    root = tmp_path / "root"
    outside.mkdir()
    root.mkdir()
    Image.new("RGB", (4, 4)).save(outside / "a.png")
    (root / "dir").mkdir()
    (root / "bad.png").write_text("not an image")
    (root / "doc.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
    agent = EurusVoiceAgent(files=_files(root))
    agent.update_chat_ctx = AsyncMock()

    for bad in (outside / "a.png", root / "dir", root / "bad.png", root / "doc.pdf"):
        assert "cannot look at that file" in await agent.look_at_screen(Mock(), path=str(bad))
    agent.update_chat_ctx.assert_not_awaited()


def test_image_files_use_look_at_screen_not_a_separate_tool():
    from livekit.agents.llm.tool_context import find_function_tools

    from eurus.agent.agent import EurusVoiceAgent

    names = {tool.id for tool in find_function_tools(EurusVoiceAgent)}
    assert "look_at_screen" in names and not {"view_image", "read_pdf"} & names
