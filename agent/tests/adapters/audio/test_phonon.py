import asyncio
import sys
import threading
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from eurus.adapters.audio import phonon
from eurus.adapters.audio.streaming import BUFFER_CHUNKS, PCM_CHUNK


@pytest.fixture
def backend(monkeypatch):
    class Engine:
        sample_rate = 24000
        languages = ["en", "fr", "de", "es", "pt"]
        voices = ["default", "test"]

        def __init__(self):
            self.calls = []
            self.closed = threading.Event()
            self.full = threading.Event()
            self.chunks = lambda text: [np.full(1920, 0.25, dtype=np.float32)]

        def add_voice(self, name, path):
            self.calls.append(("add_voice", name, path))
            self.voices = [*self.voices, name]

        @contextmanager
        def stream(self, text, *, voice):
            self.calls.append((text, voice))
            try:
                yield iter(self.chunks(text))
            finally:
                self.closed.set()

    engine = Engine()
    constructor = Mock(return_value=engine)
    monkeypatch.setitem(sys.modules, "ptts", SimpleNamespace(TTS=constructor))
    return engine, constructor


@pytest.mark.asyncio
async def test_load_reuses_engine_and_emits_pcm_with_no_cloud(backend):
    engine, constructor = backend
    speech = phonon.PhononTTS(voice="test")
    try:
        await speech.load()
        await speech.load()
        constructor.assert_called_once_with(phonon.MODEL, lang="es", device="cpu", quant="q8")
        async with speech.synthesize("Hola mundo") as stream:
            frames = [event.frame async for event in stream]
        assert all(frame.sample_rate == 24000 and frame.num_channels == 1 for frame in frames)
        pcm = np.frombuffer(b"".join(frame.data.tobytes() for frame in frames), dtype="<i2")
        assert np.all(pcm[:1920] == 8191)
        assert not np.any(pcm[1920:])
        assert engine.calls == [("Hola mundo", "test")]
        assert engine.closed.is_set()
    finally:
        await speech.aclose()
    assert speech._engine is None and not speech._workers
    with pytest.raises(RuntimeError, match="cerrado"):
        speech.synthesize("closed")


@pytest.mark.asyncio
async def test_nonfinite_and_clipped_pcm_and_large_chunks(backend):
    engine, _ = backend
    source = np.tile([np.nan, np.inf, -np.inf, 2, -2, 0.5], 1000)
    engine.chunks = lambda text: [source]
    speech = phonon.PhononTTS()
    await speech.load()
    try:
        pieces = [pcm async for pcm in speech._audio("Hola")]
        assert all(len(pcm) <= PCM_CHUNK for pcm in pieces)
        samples = np.frombuffer(b"".join(pieces), dtype="<i2")
        assert samples[:6].tolist() == [0, 32767, -32767, 32767, -32767, 16383]
        assert len(samples) == len(source)
    finally:
        await speech.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
async def test_first_audio_precedes_native_completion_and_input_end(backend, streaming):
    engine, _ = backend
    release = threading.Event()
    waiting = threading.Event()

    def chunks(text):
        yield np.ones(1920, dtype=np.float32)
        waiting.set()
        assert release.wait(3)
        yield np.ones(1920, dtype=np.float32)

    engine.chunks = chunks
    speech = phonon.PhononTTS()
    await speech.load()
    stream = speech.stream() if streaming else speech.synthesize("Hola mundo")
    try:
        if streaming:
            stream.push_text("Hola mundo. ")
        event = await asyncio.wait_for(anext(stream), 1)
        assert event.frame.sample_rate == 24000
        assert waiting.is_set() and not release.is_set() and not engine.closed.is_set()
        if streaming:
            assert not stream._input_ch.closed
    finally:
        release.set()
        await asyncio.wait_for(stream.aclose(), 1)
        await speech.aclose()
    assert engine.closed.is_set() and not speech._workers


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
async def test_full_buffer_cancels_and_following_response_has_no_stale_audio(backend, streaming):
    engine, _ = backend
    filled = threading.Event()

    def chunks(text):
        for index in range(1000 if text == "old" else 1):
            if index == BUFFER_CHUNKS * 2:
                filled.set()
            if index == BUFFER_CHUNKS * 3:
                engine.full.set()
            yield np.full(1920, 0.25 if text == "old" else 0.5, dtype=np.float32)

    engine.chunks = chunks
    speech = phonon.PhononTTS()
    await speech.load()
    stream = speech.stream() if streaming else speech.synthesize("old")
    if streaming:
        stream.push_text("old")
        stream.end_input()
    try:
        # A bounded producer must stall before reaching the thirteenth chunk.
        assert await asyncio.to_thread(filled.wait, 1)
        assert not engine.full.is_set()
        assert stream._published - stream._consumed <= PCM_CHUNK * BUFFER_CHUNKS
        await asyncio.wait_for(stream.aclose(), 1)
        assert engine.closed.is_set() and not speech._workers
        async with speech.synthesize("new") as following:
            event = await asyncio.wait_for(anext(following), 1)
            assert set(event.frame.data) == {16383}
    finally:
        await speech.aclose()


@pytest.mark.asyncio
async def test_serializes_native_streams_and_session_close_stops_active_worker(backend):
    engine, _ = backend
    release = threading.Event()
    entered = threading.Event()

    def chunks(text):
        yield np.ones(1920, dtype=np.float32)
        if text == "first":
            entered.set()
            assert release.wait(3)
        for _ in range(1000):
            yield np.ones(1920, dtype=np.float32)

    engine.chunks = chunks
    speech = phonon.PhononTTS()
    await speech.load()
    first = speech.synthesize("first")
    second = speech.synthesize("second")
    try:
        await asyncio.wait_for(anext(first), 1)
        assert await asyncio.to_thread(entered.wait, 1)
        assert engine.calls == [("first", None)]
        release.set()
        await asyncio.wait_for(first.aclose(), 1)
        await asyncio.wait_for(anext(second), 1)
        assert engine.calls == [("first", None), ("second", None)]
        await asyncio.wait_for(speech.aclose(), 1)
        assert not speech._workers and speech._engine is None
        with pytest.raises(StopAsyncIteration):
            await anext(second)
    finally:
        release.set()
        await speech.aclose()


@pytest.mark.asyncio
async def test_incremental_segments_flush_timeout_unicode_and_backlog(backend):
    engine, _ = backend
    speech = phonon.PhononTTS()
    await speech.load()
    try:
        async with speech.stream() as stream:
            stream.push_text("Hola mundo")
            await asyncio.wait_for(anext(stream), 1)
            stream.push_text(" café 🦉. ")
            stream.flush()
            stream.flush()
            stream.push_text("árbol " * 30 + "fin")
            stream.end_input()
            async for _ in stream:
                pass
            assert "".join(text for text, _ in engine.calls) == (
                "Hola mundo café 🦉. " + "árbol " * 30 + "fin"
            )
            assert all(len(text) <= 120 for text, _ in engine.calls)
            assert max(len(text) for text, _ in engine.calls) > 40
            assert stream._pending_chars == 0
        async with speech.stream() as stream:
            with pytest.raises(BufferError, match="Phonon"):
                stream.push_text("a" * 4097)
            with pytest.raises(BufferError):
                await anext(stream)
    finally:
        await speech.aclose()


@pytest.mark.asyncio
async def test_configured_segment_size_bounds_first_synthesis(backend):
    engine, _ = backend
    speech = phonon.PhononTTS(segment_chars=40, segment_timeout_ms=100)
    assert speech.options["segment_chars"] == 40 and speech.options["segment_timeout_ms"] == 100
    await speech.load()
    try:
        async with speech.stream() as stream:
            stream.push_text("palabra " * 12 + "fin")
            stream.end_input()
            async for _ in stream:
                pass
        assert len(engine.calls) > 1
        assert all(len(text) <= 40 for text, _ in engine.calls)
        assert len(engine.calls[0][0]) <= 40
    finally:
        await speech.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["rate", "languages", "voice", "native"])
async def test_bad_preparation_is_redacted_and_retryable(backend, kind):
    engine, constructor = backend
    speech = phonon.PhononTTS(voice="test")
    if kind == "rate":
        engine.sample_rate = 16000
    elif kind == "languages":
        engine.languages = ["en"]
    elif kind == "voice":
        engine.voices = ["default"]
    else:
        constructor.side_effect = RuntimeError("SECRET")
    try:
        for _ in range(2):
            with pytest.raises(RuntimeError, match="preparar modelo/voz") as error:
                await speech.load()
            assert "SECRET" not in str(error.value)
            assert error.value.__suppress_context__
            assert speech._engine is None
        engine.sample_rate = 24000
        engine.languages = list(phonon.LANGUAGES)
        engine.voices = ["test"]
        constructor.side_effect = None
        await speech.load()
        assert speech._engine is engine
    finally:
        await speech.aclose()


@pytest.mark.asyncio
async def test_spanish_checkpoint_loads_and_rejects_multilingual_weights(backend):
    engine, constructor = backend
    speech = phonon.PhononTTS(model="spanish")
    try:
        with pytest.raises(RuntimeError, match="preparar modelo/voz"):
            await speech.load()
        engine.languages = ["es"]
        await speech.load()
        assert speech.model == "gradium/phonon-40m-es"
        constructor.assert_called_with(
            "hf://gradium/phonon-40m-es", lang="es", device="cpu", quant="q8"
        )
    finally:
        await speech.aclose()


@pytest.mark.asyncio
async def test_local_checkpoint_path_and_language_do_not_use_hub(backend, tmp_path):
    _, constructor = backend
    speech = phonon.PhononTTS(model_path=str(tmp_path), language="pt")
    try:
        await speech.load()
        constructor.assert_called_once_with(str(tmp_path), lang="pt", device="cpu", quant="q8")
    finally:
        await speech.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_shape", [False, True])
async def test_native_error_closes_context_without_replaying_audio(backend, invalid_shape):
    engine, _ = backend

    def chunks(text):
        yield np.ones((2, 4) if invalid_shape else 1920)
        raise RuntimeError("SECRET")

    engine.chunks = chunks
    speech = phonon.PhononTTS()
    await speech.load()
    try:
        async with speech.synthesize("Hola mundo") as stream:
            with pytest.raises(RuntimeError, match="Phonon: falló") as error:
                async for _ in stream:
                    pass
            assert "SECRET" not in str(error.value)
        assert engine.calls == [("Hola mundo", None)]
        assert engine.closed.is_set() and not speech._workers
    finally:
        await speech.aclose()


@pytest.mark.asyncio
async def test_cancel_loading_waits_for_native_loader_and_close_drops_resources(backend):
    engine, constructor = backend
    entered = threading.Event()
    release = threading.Event()

    def load(*args, **kwargs):
        entered.set()
        assert release.wait(3)
        return engine

    constructor.side_effect = load
    speech = phonon.PhononTTS()
    loading = asyncio.create_task(speech.load())
    closing = None
    try:
        assert await asyncio.to_thread(entered.wait, 1)
        loading.cancel()
        closing = asyncio.create_task(speech.aclose())
        await asyncio.sleep(0)
        assert not closing.done()
    finally:
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await loading
        if closing is not None:
            await asyncio.wait_for(closing, 1)
        await speech.aclose()
    assert speech._engine is None


@pytest.mark.asyncio
async def test_missing_runtime_has_actionable_install_instructions(monkeypatch):
    monkeypatch.setitem(sys.modules, "ptts", None)
    speech = phonon.PhononTTS()
    try:
        with pytest.raises(RuntimeError, match="grupo voice"):
            await speech.load()
    finally:
        await speech.aclose()


@pytest.mark.asyncio
async def test_voice_path_registers_cloned_voice_before_validation(backend):
    engine, _ = backend
    speech = phonon.PhononTTS(voice="atento", voice_path="storage/models/phonon-voices/a.st")
    try:
        await speech.load()
    finally:
        await speech.aclose()
    assert engine.calls[0][:2] == ("add_voice", "atento")
    assert engine.calls[0][2].endswith("storage/models/phonon-voices/a.st")
    assert "atento" in engine.voices


@pytest.mark.asyncio
async def test_reading_voice_is_registered_and_used_only_for_read_audio(backend):
    engine, _ = backend
    speech = phonon.PhononTTS(voice="test")
    speech.reading_voice, speech.reading_voice_path = "lectora", "storage/voices/lectora.st"
    try:
        await speech.load()
        assert engine.calls[0][:2] == ("add_voice", "lectora")
        assert [pcm async for pcm in speech.read_audio("Leyendo.")]
        async with speech.synthesize("Hola") as stream:
            assert [event async for event in stream]
        assert engine.calls[1:] == [("Leyendo.", "lectora"), ("Hola", "test")]
    finally:
        await speech.aclose()


@pytest.mark.asyncio
async def test_read_audio_without_reading_voice_uses_the_configured_one(backend):
    engine, _ = backend
    speech = phonon.PhononTTS(voice="test")
    try:
        await speech.load()
        assert [pcm async for pcm in speech.read_audio("Leyendo.")]
        assert engine.calls == [("Leyendo.", "test")]
    finally:
        await speech.aclose()


@pytest.mark.asyncio
async def test_missing_reading_voice_fails_preparation(backend):
    speech = phonon.PhononTTS(voice="test")
    speech.reading_voice = "ausente"
    with pytest.raises(RuntimeError, match="Phonon"):
        await speech.load()
    await speech.aclose()


@pytest.mark.asyncio
async def test_read_audio_shares_the_generation_lock_with_eurus_voice(backend):
    engine, _ = backend
    release = threading.Event()

    def chunks(text):
        yield np.ones(1920, dtype=np.float32)
        if text == "lectura":
            assert release.wait(3)

    engine.chunks = chunks
    speech = phonon.PhononTTS()
    await speech.load()
    reading = speech.read_audio("lectura")
    voice = speech.synthesize("respuesta")
    try:
        await asyncio.wait_for(anext(reading), 1)
        pending = asyncio.ensure_future(anext(voice))
        await asyncio.sleep(0.1)
        assert not pending.done() and engine.calls == [("lectura", None)]
        release.set()
        await asyncio.wait_for(reading.aclose(), 1)  # an interrupted reading frees the engine
        await asyncio.wait_for(pending, 1)
        assert engine.calls == [("lectura", None), ("respuesta", None)]
    finally:
        release.set()
        await speech.aclose()
