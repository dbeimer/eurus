import asyncio
import struct
from contextlib import aclosing
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from eurus.adapters.audio import pocket_tts as pocket


@pytest.mark.asyncio
async def test_first_pcm_arrives_before_generation_finishes_and_close_cancels(monkeypatch):
    speech = pocket.PocketTTS()
    finish = asyncio.Event()
    stopped = asyncio.Event()

    async def generate(text, timeout):
        try:
            yield b"\x01\x00" * 1920
            await finish.wait()
            yield b"\x02\x00" * 1920
        finally:
            stopped.set()

    monkeypatch.setattr(speech, "_audio", generate)
    stream = speech.synthesize("Hola mundo")
    try:
        event = await asyncio.wait_for(anext(stream), 1)
        assert event.frame.sample_rate == 24000
        assert event.frame.num_channels == 1
        assert not finish.is_set() and not stream.done
        await asyncio.wait_for(stream.aclose(), 1)
        assert stopped.is_set()
        with pytest.raises(StopAsyncIteration):
            await anext(stream)
    finally:
        await speech.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
async def test_slow_consumer_is_bounded_cancel_with_full_buffer_and_next_is_clean(
    monkeypatch, streaming
):
    speech = pocket.PocketTTS()
    full = asyncio.Event()

    async def generate(text, timeout):
        for index in range(100 if "old" in text else 1):
            if index == pocket.BUFFER_CHUNKS:
                full.set()
            yield (b"\x01\x00" if "old" in text else b"\x02\x00") * 1920

    monkeypatch.setattr(speech, "_audio", generate)
    if streaming:
        stream = speech.stream()
        stream.push_text("old response")
        stream.end_input()
    else:
        stream = speech.synthesize("old response")
    try:
        await asyncio.wait_for(full.wait(), 1)
        assert stream._published - stream._consumed <= pocket.PCM_CHUNK * pocket.BUFFER_CHUNKS
        await asyncio.wait_for(stream.aclose(), 1)
        async with speech.synthesize("new response") as following:
            event = await asyncio.wait_for(anext(following), 1)
            assert set(event.frame.data) == {2}
    finally:
        await speech.aclose()


@pytest.mark.asyncio
async def test_incremental_text_flush_then_more_text_drains_once(monkeypatch):
    speech = pocket.PocketTTS(segment_timeout_ms=10)
    texts = []

    async def generate(text, timeout):
        texts.append(text)
        yield b"\x01\x00" * 1920

    monkeypatch.setattr(speech, "_audio", generate)
    async with speech.stream() as stream:
        stream.push_text("Hola mundo. ")
        await asyncio.wait_for(anext(stream), 1)
        assert not stream._input_ch.closed
        stream.push_text("¿Qué tal?")
        stream.flush()
        stream.flush()
        stream.push_text(" Última frase 🦉")
        stream.end_input()
        stream.end_input()
        async for _ in stream:
            pass
        assert "".join(texts) == "Hola mundo. ¿Qué tal? Última frase 🦉"
        assert stream._pending_chars == 0
    await speech.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["", "   ", "\n"])
async def test_empty_input_does_not_request_audio(monkeypatch, text):
    speech = pocket.PocketTTS()
    generate = Mock(side_effect=AssertionError("empty audio request"))
    monkeypatch.setattr(speech, "_audio", generate)
    async with speech.stream() as stream:
        stream.push_text(text)
        stream.end_input()
        assert [event async for event in stream] == []
    async with speech.synthesize(text) as stream:
        assert [event async for event in stream] == []
    generate.assert_not_called()
    await speech.aclose()


@pytest.mark.asyncio
async def test_text_backlog_is_rejected_without_silent_loss():
    speech = pocket.PocketTTS()
    stream = speech.stream()
    try:
        with pytest.raises(BufferError):
            stream.push_text("a" * (pocket.MAX_PENDING_CHARS + 1))
        assert stream._pending_chars == 0
        assert stream._pushed_text == ""
        with pytest.raises(BufferError):
            await asyncio.wait_for(anext(stream), 1)
    finally:
        await speech.aclose()


@pytest.mark.asyncio
async def test_segmenter_keeps_unicode_and_text_without_punctuation():
    text = "árbol 🦉 café " * 20 + "終わり"

    async def events():
        yield text
        yield pocket.PocketSynthesizeStream._FlushSentinel()

    state = SimpleNamespace(
        _tts=SimpleNamespace(options={"segment_chars": 16, "segment_timeout_ms": 150}),
        _input_ch=events(),
        _FlushSentinel=pocket.PocketSynthesizeStream._FlushSentinel,
    )
    segments = [segment async for segment in pocket.PocketSynthesizeStream._segments(state)]
    assert "".join(segments) == text
    assert all(len(segment) <= 16 for segment in segments)


@pytest.mark.asyncio
async def test_segmenter_timeout_uses_deadline_with_controlled_clock(monkeypatch):
    now = 10.0
    waits = []

    async def events():
        yield "Hola mundo"

    async def wait_for(awaitable, timeout):
        nonlocal now
        waits.append(timeout)
        if len(waits) == 2:
            now += timeout
            awaitable.close()
            raise TimeoutError
        return await awaitable

    state = SimpleNamespace(
        _tts=SimpleNamespace(options={"segment_chars": 120, "segment_timeout_ms": 150}),
        _input_ch=events(),
        _FlushSentinel=pocket.PocketSynthesizeStream._FlushSentinel,
    )
    with monkeypatch.context() as patch:
        patch.setattr(pocket.asyncio, "get_running_loop", lambda: SimpleNamespace(time=lambda: now))
        patch.setattr(pocket.asyncio, "wait_for", wait_for)
        segments = [segment async for segment in pocket.PocketSynthesizeStream._segments(state)]
    assert segments == ["Hola mundo"]
    assert waits[1] == pytest.approx(0.150)


def wav_header(rate=24000, encoding=1):
    return (
        b"RIFF"
        + struct.pack("<I", 2000000036)
        + b"WAVEfmt "
        + struct.pack("<IHHIIHH", 16, encoding, 1, rate, rate * 2, 2, 16)
        + b"data"
        + struct.pack("<I", 2000000000)
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("header", [wav_header(22050), wav_header(encoding=3), b"broken"])
async def test_rejects_invalid_rate_float_nonfinite_transport_and_bad_header(header):
    speech = pocket.PocketTTS()
    speech._url = "http://127.0.0.1:1"
    speech._process = SimpleNamespace(returncode=None)
    response = SimpleNamespace(
        status=200, content=SimpleNamespace(readexactly=AsyncMock(return_value=header))
    )
    context = Mock(
        __aenter__=AsyncMock(return_value=response), __aexit__=AsyncMock(return_value=False)
    )
    speech._http = Mock(post=Mock(return_value=context))
    try:
        with pytest.raises(RuntimeError, match="PCM16"):
            async for _ in speech._audio("Hola"):
                pass
        context.__aexit__.assert_awaited_once()
    finally:
        speech._http = speech._process = None
        speech._url = None
        await speech.aclose()


@pytest.mark.asyncio
async def test_http_chunks_reassemble_samples_and_close_releases_generation_lock():
    speech = pocket.PocketTTS()
    speech._url = "http://127.0.0.1:1"
    speech._process = SimpleNamespace(returncode=None)

    async def chunks(size):
        yield b"\x01"
        yield b"\x00\x02\x00"

    response = SimpleNamespace(
        status=200,
        content=SimpleNamespace(
            readexactly=AsyncMock(return_value=wav_header()),
            iter_chunked=chunks,
        ),
    )
    context = Mock(
        __aenter__=AsyncMock(return_value=response), __aexit__=AsyncMock(return_value=False)
    )
    speech._http = Mock(post=Mock(return_value=context))
    try:
        async with aclosing(speech._audio("Hola")) as audio:
            assert await anext(audio) == b"\x01\x00\x02\x00"
        assert not speech._generation_lock.locked()
        context.__aexit__.assert_awaited_once()
    finally:
        speech._http = speech._process = None
        speech._url = None
        await speech.aclose()


@pytest.mark.asyncio
async def test_worker_error_is_propagated_and_does_not_replay_partial_audio(monkeypatch):
    speech = pocket.PocketTTS()
    calls = []

    async def generate(text, timeout):
        calls.append(text)
        yield b"\x01\x00" * 1920
        await asyncio.sleep(0)
        raise RuntimeError("native failure")

    monkeypatch.setattr(speech, "_audio", generate)
    async with speech.synthesize("Hola mundo") as stream:
        with pytest.raises(RuntimeError, match="native failure"):
            async for _ in stream:
                pass
    assert calls == ["Hola mundo"]
    await speech.aclose()


@pytest.mark.asyncio
async def test_load_reuses_process_and_voice_warmup_closes_idempotently(monkeypatch, tmp_path):
    binary = tmp_path / "pocket-tts"
    binary.write_text("unused")
    binary.chmod(0o700)
    reader = asyncio.StreamReader()
    reader.feed_data(b"INFO: Server running on http://127.0.0.1:18000\n")
    process = SimpleNamespace(stderr=reader, returncode=None, send_signal=Mock())

    async def wait():
        process.returncode = 0
        reader.feed_eof()

    process.wait = AsyncMock(side_effect=wait)
    spawn = AsyncMock(return_value=process)
    monkeypatch.setattr(pocket.asyncio, "create_subprocess_exec", spawn)
    http = Mock(close=AsyncMock())
    monkeypatch.setattr(pocket.aiohttp, "ClientSession", Mock(return_value=http))
    speech = pocket.PocketTTS(binary_path=str(binary), cache_dir=str(tmp_path))
    requests = []

    async def warmup(text):
        requests.append(text)
        yield b"\x00\x00"

    monkeypatch.setattr(speech, "_audio", warmup)
    await speech.load()
    await speech.load()
    assert requests == ["Hola."]
    spawn.assert_awaited_once()
    assert spawn.call_args.kwargs["env"]["HF_HOME"] == str(tmp_path)
    assert "--quantize" in spawn.call_args.args
    await speech.aclose()
    await speech.aclose()
    process.wait.assert_awaited_once()
    http.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_load_failure_releases_process_and_retry_is_possible(monkeypatch, tmp_path):
    binary = tmp_path / "pocket-tts"
    binary.write_text("unused")
    binary.chmod(0o700)
    reader = asyncio.StreamReader()
    reader.feed_eof()
    process = SimpleNamespace(stderr=reader, returncode=1, wait=AsyncMock())
    spawn = AsyncMock(return_value=process)
    monkeypatch.setattr(pocket.asyncio, "create_subprocess_exec", spawn)
    speech = pocket.PocketTTS(binary_path=str(binary))
    for _ in range(2):
        with pytest.raises(RuntimeError, match="preparar modelo/voz"):
            await speech.load()
        assert speech._process is None and speech._url is None
    assert spawn.await_count == 2
    await speech.aclose()


@pytest.mark.asyncio
async def test_missing_optional_binary_has_install_instructions(tmp_path):
    speech = pocket.PocketTTS(binary_path=str(tmp_path / "missing"))
    with pytest.raises(RuntimeError, match="Instala el binario"):
        await speech.load()
    await speech.aclose()


@pytest.mark.asyncio
async def test_read_audio_uses_the_single_server_voice(monkeypatch):
    speech = pocket.PocketTTS()
    speech.reading_voice = "otra"  # Pocket ignores a reading voice
    calls = []

    async def generate(text, timeout=30):
        calls.append(text)
        yield b"\x01\x00" * 1920

    monkeypatch.setattr(speech, "_audio", generate)
    try:
        assert [pcm async for pcm in speech.read_audio("Leyendo.")] == [b"\x01\x00" * 1920]
        assert calls == ["Leyendo."]
    finally:
        await speech.aclose()
