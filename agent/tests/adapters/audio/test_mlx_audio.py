import json

import httpx2 as httpx
import numpy as np
import pytest

from eurus.adapters.audio import mlx_audio
from eurus.config.paths import project_path
from eurus.config.settings import ConfigurationError, mlx_audio_options


def recorder(body: bytes = b"\x00\x01" * 2400, status: int = 200):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, content=body, headers={"content-type": "audio/pcm"})

    return seen, httpx.MockTransport(handler)


def payload(request: httpx.Request) -> dict:
    return json.loads(request.content)


@pytest.mark.asyncio
async def test_transport_adds_streaming_fields_only_to_speech_requests():
    seen, inner = recorder()
    transport = mlx_audio.StreamingSpeechTransport(
        {"stream": True, "streaming_interval": 0.16}, inner
    )
    async with httpx.AsyncClient(transport=transport, base_url="http://mlx") as client:
        await client.post("/v1/audio/speech", json={"input": "Hola", "voice": "default"})
        await client.post("/v1/audio/transcriptions", json={"model": "whisper"})
    speech, other = seen
    assert payload(speech) == {
        "input": "Hola",
        "voice": "default",
        "stream": True,
        "streaming_interval": 0.16,
    }
    assert int(speech.headers["content-length"]) == len(speech.content)
    assert payload(other) == {"model": "whisper"}


@pytest.mark.asyncio
async def test_synthesize_streams_pcm_from_the_server():
    seen, inner = recorder(np.full(4800, 1000, dtype=np.int16).tobytes())
    speech = mlx_audio.MlxAudioTTS(transport=inner)
    try:
        frames = [event.frame async for event in speech.synthesize("Hola, soy Eurus.")]
    finally:
        await speech.aclose()
    body = payload(seen[0])
    assert seen[0].url.path == "/v1/audio/speech"
    assert body["model"] == "gradium/phonon-40m-es"
    assert body["voice"] == "default"
    assert body["response_format"] == "pcm"
    assert body["stream"] is True and body["streaming_interval"] == 0.16
    assert sum(f.samples_per_channel for f in frames) >= 4800  # the emitter pads the tail
    assert all(f.sample_rate == 24000 for f in frames)


@pytest.mark.asyncio
async def test_stream_false_sends_the_plain_openai_request():
    seen, inner = recorder()
    speech = mlx_audio.MlxAudioTTS(transport=inner, stream=False)
    try:
        [_ async for _ in speech.synthesize("Hola.")]
    finally:
        await speech.aclose()
    assert "stream" not in payload(seen[0])


@pytest.mark.asyncio
async def test_load_warms_up_and_explains_a_missing_server():
    seen, inner = recorder()
    speech = mlx_audio.MlxAudioTTS(transport=inner)
    await speech.load()
    assert payload(seen[0])["input"] == mlx_audio.WARMUP_TEXT
    await speech.aclose()

    def refuse(request):
        raise httpx.ConnectError("refused", request=request)

    down = mlx_audio.MlxAudioTTS(transport=httpx.MockTransport(refuse))
    with pytest.raises(RuntimeError, match="mlx_audio.server"):
        await down.load()
    await down.aclose()


def test_relative_voice_files_resolve_from_the_project():
    assert mlx_audio.resolve_voice("default") == "default"
    assert mlx_audio.resolve_voice("hf://gradium/phonon-voices/v.safetensors").startswith("hf://")
    relative = "storage/models/phonon-voices/halsey.safetensors"
    assert mlx_audio.resolve_voice(relative) == str(project_path(relative))


@pytest.mark.parametrize(
    "options",
    [
        {"unknown": 1},
        {"base_url": "localhost:8000"},
        {"model": " "},
        {"voice": ""},
        {"stream": "yes"},
        {"streaming_interval": 0.01},
        {"streaming_interval": True},
    ],
)
def test_options_reject_invalid_values(options):
    with pytest.raises(ConfigurationError):
        mlx_audio_options(options)


def test_options_defaults():
    assert (
        mlx_audio_options({})
        == mlx_audio.mlx_audio_options({})
        == {
            "base_url": "http://localhost:8000/v1",
            "model": "gradium/phonon-40m-es",
            "voice": "default",
            "stream": True,
            "streaming_interval": 0.16,
        }
    )
