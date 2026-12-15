import asyncio
import json
from array import array
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
import pytest_asyncio
from aiohttp import web
from livekit import rtc
from livekit.agents import APIConnectionError, stt

from eurus.adapters.audio.nemotron import LocalNemotronSTT

CAPTURE = json.loads((Path(__file__).parents[2] / "fixtures/nemotron-v0.3.0.json").read_text())
FINAL = next(e for e in CAPTURE["transcription"] if "transcript" in e)


@pytest.mark.asyncio
async def test_managed_server_starts_on_load_and_stops_on_close(server, monkeypatch):
    process = Mock(returncode=None, wait=AsyncMock(return_value=0))
    spawn = AsyncMock(return_value=process)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    engine = LocalNemotronSTT(manage_server=True, base_url=server["url"])
    spawn.assert_not_called()
    await engine.load()
    await engine.load()
    spawn.assert_awaited_once()
    args = spawn.call_args.args
    assert args[args.index("--port") + 1] == server["url"].rsplit(":", 1)[1]
    assert "--asr.endpointing.enable=false" in args
    await engine.aclose()
    await engine.aclose()
    process.terminate.assert_called_once()
    process.wait.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["offline", "redirect"])
async def test_managed_server_is_released_on_failed_load(server, monkeypatch, mode):
    server["mode"] = mode
    process = Mock(returncode=None, wait=AsyncMock(return_value=0))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(return_value=process))
    engine = LocalNemotronSTT(manage_server=True, base_url=server["url"], timeout_seconds=0.1)
    with pytest.raises(RuntimeError, match="Nemotron local"):
        await engine.load()
    assert engine._client is None and engine._process is None
    process.terminate.assert_called_once()
    await engine.aclose()


@pytest.mark.asyncio
async def test_managed_server_forces_shutdown_after_timeout(monkeypatch):
    engine = LocalNemotronSTT(manage_server=True)
    process = Mock(returncode=None, wait=AsyncMock(side_effect=[TimeoutError, 0]))
    engine._process = process
    await engine.aclose()
    process.terminate.assert_called_once()
    process.kill.assert_called_once()
    assert process.wait.await_count == 2


@pytest.mark.asyncio
async def test_cancelled_preparation_stops_managed_server(monkeypatch):
    started = asyncio.Event()
    process = Mock(returncode=None, wait=AsyncMock(return_value=0))

    async def spawn(*args, **kwargs):
        started.set()
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    engine = LocalNemotronSTT(manage_server=True, base_url="http://127.0.0.1:1")
    loading = asyncio.create_task(engine.load())
    await started.wait()
    loading.cancel()
    with pytest.raises(asyncio.CancelledError):
        await loading
    assert engine._process is None and engine._client is None
    process.terminate.assert_called_once()


@pytest.fixture(autouse=True)
def vocabulary(monkeypatch, tmp_path):
    """No personal VOCABULARY.md: each test writes the terms it needs."""
    monkeypatch.setattr("eurus.adapters.audio.mlx_whisper.MEMORY_DIR", tmp_path)
    return tmp_path / "VOCABULARY.md"


@pytest_asyncio.fixture
async def server():
    state = {"mode": "ok", "audio": [], "sessions": [], "closed": asyncio.Event(), "commits": 0}

    async def ready(request):
        if state["mode"] == "redirect":
            raise web.HTTPFound("http://127.0.0.1:1/forbidden")
        return web.json_response({"ready": True, "capabilities": ["asr"]})

    async def models(request):
        return web.json_response(
            {
                "data": [
                    {
                        "id": "nemotron-3.5",
                        "capability": "transcription",
                        "streaming": state["mode"] != "offline",
                    }
                ]
            }
        )

    async def websocket(request):
        if state["mode"] == "ws_redirect":
            raise web.HTTPFound("http://127.0.0.1:1/forbidden")
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        sequence = 0

        async def send(event):
            nonlocal sequence
            sequence += 1
            await ws.send_json(event | {"event_id": str(sequence)})

        await send(CAPTURE["handshake"][0])
        try:
            async for message in ws:
                if message.type == web.WSMsgType.BINARY:
                    state["audio"].append(message.data)
                    if state["mode"] == "disconnect":
                        await ws.close()
                    elif state["mode"] == "invalid":
                        await ws.send_str("[]")
                    elif state["mode"] == "error":
                        await send({"type": "error", "error": {"message": "SECRET"}})
                    elif state["mode"] != "silent":
                        await send(CAPTURE["transcription"][0])
                else:
                    event = json.loads(message.data)
                    if event["type"] == "session.update":
                        state["sessions"].append(event["session"])
                        await send(CAPTURE["handshake"][1])
                    elif event["type"] == "input_audio_buffer.commit":
                        state["commits"] += 1
                        if state["mode"] == "timeout":
                            continue
                        final = FINAL if state["mode"] != "silent" else FINAL | {"transcript": ""}
                        await send(final)
                        # A repeated wire event is not a second utterance.
                        await ws.send_json(final | {"event_id": str(sequence)})
                        await send({"type": "input_audio_buffer.committed"})
        finally:
            state["closed"].set()
        return ws

    app = web.Application()
    app.router.add_get("/ready", ready)
    app.router.add_get("/v1/models", models)
    app.router.add_get("/v1/audio/transcriptions/realtime", websocket)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    state["url"] = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
    yield state
    await runner.cleanup()


def frame(rate=16000, channels=1):
    samples = array("h", [1000, 3000] if channels == 2 else [2000]) * (rate // 10)
    return rtc.AudioFrame(samples.tobytes(), rate, channels, rate // 10)


@pytest.mark.asyncio
async def test_streams_before_end_resamples_and_drains_without_duplicate_final(server):
    async with LocalNemotronSTT(base_url=server["url"]) as engine:
        await engine.load()
        assert engine.model == "nemotron-3.5"
        async with engine.stream() as stream:
            stream.push_frame(frame(24000, 2))
            first = await asyncio.wait_for(anext(stream), 2)
            assert first.type == stt.SpeechEventType.INTERIM_TRANSCRIPT
            assert first.alternatives[0].text == "Hola"
            stream.flush()
            final = await asyncio.wait_for(anext(stream), 2)
            assert final.type == stt.SpeechEventType.INTERIM_TRANSCRIPT  # resampler tail
            final = await asyncio.wait_for(anext(stream), 2)
            assert final.type == stt.SpeechEventType.FINAL_TRANSCRIPT
            assert final.alternatives[0].text == FINAL["transcript"]
            stream.end_input()
            assert [ev async for ev in stream] == []
        pcm = b"".join(server["audio"])
        assert 1590 <= len(pcm) // 2 <= 1610
        assert 1900 <= array("h", pcm)[500] <= 2100
        assert server["commits"] == 1
        assert server["sessions"][0] == {"language": "es-ES", "sample_rate": 16000}
    assert engine._client is None and not engine._streams


@pytest.mark.asyncio
async def test_identical_consecutive_utterances_are_not_deduplicated(server):
    async with LocalNemotronSTT(base_url=server["url"]) as engine:
        await engine.load()
        async with engine.stream() as stream:
            for _ in range(2):
                stream.push_frame(frame())
                stream.flush()
                assert (await anext(stream)).type == stt.SpeechEventType.INTERIM_TRANSCRIPT
                assert (await anext(stream)).type == stt.SpeechEventType.FINAL_TRANSCRIPT
            stream.end_input()
            assert [ev async for ev in stream] == []
        assert server["commits"] == 2


@pytest.mark.asyncio
async def test_silence_and_empty_input_do_not_invent_transcripts(server):
    server["mode"] = "silent"
    async with LocalNemotronSTT(base_url=server["url"]) as engine:
        await engine.load()
        for audio in (False, True):
            async with engine.stream() as stream:
                if audio:
                    stream.push_frame(frame())
                stream.end_input()
                assert [ev async for ev in stream] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["invalid", "disconnect", "timeout", "error", "ws_redirect"])
async def test_stream_failures_are_terminal_and_close_connections(server, mode):
    server["mode"] = mode
    async with LocalNemotronSTT(base_url=server["url"], timeout_seconds=0.2) as engine:
        await engine.load()
        async with engine.stream() as stream:
            stream.push_frame(frame())
            stream.end_input()
            with pytest.raises(APIConnectionError) as error:
                async for event in stream:
                    assert event.type != stt.SpeechEventType.FINAL_TRANSCRIPT
            assert not error.value.retryable
            assert "SECRET" not in str(error.value)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["redirect", "offline"])
async def test_readiness_rejects_redirects_and_batch_models(server, mode):
    server["mode"] = mode
    async with LocalNemotronSTT(base_url=server["url"]) as engine:
        with pytest.raises(RuntimeError, match="servidor"):
            await engine.load()
        assert engine._client is None


@pytest.mark.asyncio
async def test_cancel_closes_stream_without_final_and_bounds_backlog(server):
    async with LocalNemotronSTT(base_url=server["url"]) as engine:
        await engine.load()
        stream = engine.stream()
        stream.push_frame(frame())
        await anext(stream)
        await stream.aclose()
        await asyncio.wait_for(server["closed"].wait(), 2)
        assert server["commits"] == 0
        stream = engine.stream()
        with pytest.raises(APIConnectionError, match="5 segundos"):
            for _ in range(60):
                stream.push_frame(frame())
        await stream.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("boost", [10, 0])
async def test_vocabulary_goes_as_speech_contexts_unless_boost_is_zero(server, vocabulary, boost):
    vocabulary.write_text("# VOCABULARY\n- Acme\n- Ana\n")
    async with LocalNemotronSTT(base_url=server["url"], hotword_boost=boost) as engine:
        await engine.load()
        async with engine.stream() as stream:
            stream.push_frame(frame())
            await asyncio.wait_for(anext(stream), 2)
            stream.end_input()
    expected = [{"phrases": ["Acme", "Ana"], "boost": 10}] if boost else None
    assert server["sessions"][0].get("speech_contexts") == expected
