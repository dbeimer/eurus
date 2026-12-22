"""Phonon (or another model) served by mlx-audio, through LiveKit's OpenAI TTS plugin.

mlx-audio (`mlx_audio.server`) runs the model on the Mac's GPU with MLX and speaks the OpenAI
speech API. The plugin never asks for streaming, so a small HTTP transport adds mlx-audio's
`stream` and `streaming_interval` fields: PCM chunks arrive while the sentence is generated,
not after it. See docs/mlx-audio-tts.md.
"""

import json
import uuid

import httpx2 as httpx
import openai
from livekit.plugins import openai as lk_openai

from eurus.config.paths import project_path
from eurus.config.settings import mlx_audio_options

SAMPLE_RATE = 24000  # Phonon; mlx-audio sends 16-bit mono PCM at the model's rate.
WARMUP_TEXT = "Hola."
WARMUP_TIMEOUT = 300.0  # The first request may download and load the model.


def server_error(base_url: str) -> str:
    return (
        f"mlx-audio: no responde en {base_url}. Arranca `mlx_audio.server --port 8000` "
        "y comprueba el modelo y la voz; ver docs/mlx-audio-tts.md"
    )


class StreamingSpeechTransport(httpx.AsyncBaseTransport):
    """Adds fields the OpenAI plugin can't send to every `/audio/speech` request body."""

    def __init__(self, extra: dict, inner: httpx.AsyncBaseTransport | None = None):
        self._extra = extra
        self._inner = inner or httpx.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if self._extra and request.method == "POST" and request.url.path.endswith("/audio/speech"):
            body = json.loads(request.content or b"{}") | self._extra
            headers = [(k, v) for k, v in request.headers.raw if k.lower() != b"content-length"]
            request = httpx.Request(
                request.method,
                request.url,
                headers=headers,
                content=json.dumps(body).encode(),
                extensions=request.extensions,
            )
        response = await self._inner.handle_async_request(request)
        # mlx-audio sends no request id; LiveKit logs a warning for every sentence without one.
        response.headers.setdefault("x-request-id", f"mlx-{uuid.uuid4().hex[:12]}")
        return response

    async def aclose(self) -> None:
        await self._inner.aclose()


def resolve_voice(voice: str) -> str:
    """A relative `.safetensors` path is resolved from the Eurus root; the server reads it."""
    if voice.endswith(".safetensors") and "://" not in voice:
        return str(project_path(voice))
    return voice


class MlxAudioTTS(lk_openai.TTS):
    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None, **options):
        self.options = mlx_audio_options(options)
        extra = (
            {"stream": True, "streaming_interval": self.options["streaming_interval"]}
            if self.options["stream"]
            else {}
        )
        self._http = httpx.AsyncClient(
            transport=StreamingSpeechTransport(extra, transport),
            timeout=httpx.Timeout(connect=5.0, read=30.0, write=5.0, pool=5.0),
        )
        self._openai = openai.AsyncClient(
            api_key="mlx-audio",  # The local server ignores it; the SDK requires one.
            base_url=self.options["base_url"],
            max_retries=0,
            http_client=self._http,
        )
        super().__init__(
            model=self.options["model"],
            voice=resolve_voice(self.options["voice"]),
            response_format="pcm",
            sample_rate=SAMPLE_RATE,
            client=self._openai,
        )

    @property
    def provider(self) -> str:
        return "mlx-audio"

    async def load(self) -> None:
        """Ask for a short phrase so the server loads the model before the first turn."""
        try:
            async with self._openai.audio.speech.with_streaming_response.create(
                input=WARMUP_TEXT,
                model=self.options["model"],
                voice=resolve_voice(self.options["voice"]),
                response_format="pcm",
                timeout=httpx.Timeout(WARMUP_TIMEOUT, connect=5.0),
            ) as response:
                await response.read()
        except (openai.APIError, httpx.HTTPError) as error:
            raise RuntimeError(server_error(self.options["base_url"])) from error

    async def aclose(self) -> None:
        await super().aclose()
        await self._openai.close()
