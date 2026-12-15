import asyncio
from array import array

import pytest
import pytest_asyncio
from aiohttp import web
from livekit import rtc
from livekit.agents import APIConnectionError, stt

from eurus.adapters.audio.whisperlivekit import WhisperLiveKitSTT
from eurus.config.settings import ConfigurationError, whisperlivekit_options


@pytest_asyncio.fixture
async def server():
    """WhisperLiveKit 0.2.28's `/asr` with --pcm-input: the whole transcript on every update
    (committed lines plus the tentative buffer); an empty frame drains it and stops."""
    state = {"queries": [], "audio": [], "model": "mlx-whisper/small", "pcm": True}

    async def health(request):
        return web.json_response({"status": "ok", "ready": True})

    async def models(request):
        return web.json_response({"data": [{"id": state["model"]}]})

    async def listen(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        state["queries"].append(dict(request.query))
        await ws.send_json({"type": "config", "useAudioWorklet": state["pcm"], "mode": "full"})
        words = []

        def update(buffer=""):
            lines = [{"speaker": -2, "text": ""}, {"speaker": 1, "text": " ".join(words)}]
            return {
                "status": "active_transcription",
                "lines": lines,
                "buffer_transcription": buffer,
            }

        async for message in ws:
            if message.data:
                state["audio"].append(message.data)
                words.append(f"palabra{len(state['audio'])}")
                await ws.send_json(update(buffer="tentativa"))
            else:  # empty frame: drain and stop
                words.append("fin.")
                await ws.send_json(update())
                await ws.send_json({"type": "ready_to_stop"})
                await ws.close()
        return ws

    app = web.Application()
    app.router.add_get("/health", health)
    app.router.add_get("/v1/models", models)
    app.router.add_get("/asr", listen)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    state["url"] = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
    yield state
    await runner.cleanup()


def frame(rate=48000, channels=1):
    samples = array("h", [1000, 3000] if channels == 2 else [2000]) * (rate // 10)
    return rtc.AudioFrame(samples.tobytes(), rate, channels, rate // 10)


async def until(stream, kind, contains=""):
    """The first event of `kind` with `contains`: resampling splits a frame into several sends."""
    while True:
        event = await asyncio.wait_for(anext(stream), 2)
        if event.type == kind and contains in event.alternatives[0].text:
            return event.alternatives[0].text


@pytest.mark.asyncio
async def test_partials_while_speaking_and_one_final_per_utterance(server, monkeypatch, tmp_path):
    monkeypatch.setattr("eurus.adapters.audio.mlx_whisper.MEMORY_DIR", tmp_path)
    (tmp_path / "VOCABULARY.md").write_text("- Acme\n", encoding="utf-8")
    async with WhisperLiveKitSTT(base_url=server["url"], prompt="Habla Ana.") as engine:
        await engine.load()
        assert engine.model == "mlx-whisper/small"
        async with engine.stream() as stream:
            stream.push_frame(frame(48000, 2))
            first = await until(stream, stt.SpeechEventType.INTERIM_TRANSCRIPT)
            assert first == "palabra1 tentativa"  # silence line dropped, buffer appended
            stream.push_frame(frame())
            await until(stream, stt.SpeechEventType.INTERIM_TRANSCRIPT, "palabra1 palabra2")
            stream.flush()
            final = await until(stream, stt.SpeechEventType.FINAL_TRANSCRIPT)
            assert final.startswith("palabra1 palabra2") and final.endswith("fin.")
            assert "tentativa" not in final
            stream.push_frame(frame())  # next utterance: a new connection
            stream.flush()
            assert await until(stream, stt.SpeechEventType.FINAL_TRANSCRIPT)
            stream.end_input()
            assert [e async for e in stream if e.type == stt.SpeechEventType.FINAL_TRANSCRIPT] == []
    assert len(server["queries"]) == 2
    context = "Habla Ana. Nombres que usamos: Acme."
    assert server["queries"] == [{"language": "es", "context": context}] * 2
    pcm = array("h", b"".join(server["audio"]))
    assert 4700 <= len(pcm) <= 4810  # 3 × 100 ms at 48 kHz, sent as 16 kHz mono
    assert 1900 <= pcm[700] <= 2100  # stereo 1000/3000 averaged


@pytest.mark.asyncio
async def test_a_server_without_pcm_input_is_an_error(server):
    server["pcm"] = False
    async with WhisperLiveKitSTT(base_url=server["url"]) as engine:
        await engine.load()
        async with engine.stream() as stream:
            stream.push_frame(frame())
            stream.flush()
            with pytest.raises(APIConnectionError):
                async for _ in stream:
                    pass


@pytest.mark.asyncio
async def test_load_refuses_a_server_with_another_model(server):
    server["model"] = "mlx-whisper/large-v3-turbo"
    engine = WhisperLiveKitSTT(base_url=server["url"])
    with pytest.raises(RuntimeError, match="mlx-whisper/small"):
        await engine.load()
    await engine.aclose()


def test_options_default_to_the_current_whisper_and_stay_in_loopback():
    assert whisperlivekit_options({}) == {
        "base_url": "http://127.0.0.1:8000",
        "language": "es",
        "timeout_seconds": 30,
        "model": "small",
        "backend": "mlx-whisper",
        "prompt": "",
    }
    for bad in ({"base_url": "http://example.com:8000"}, {"right_context": 1}, {"model": "a b"}):
        with pytest.raises(ConfigurationError):
            whisperlivekit_options(bad)
