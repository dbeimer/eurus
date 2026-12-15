"""Shared voice components for room workers and the local console."""

import asyncio
import os

from livekit.agents import AgentSession, inference, stt
from livekit.plugins import openai

from eurus.adapters.livekit.resources import close_components
from eurus.config.paths import TOKEN_PATH

# Tool rounds per turn before LiveKit ends it with no reply (SDK default 3). Browsing with
# playwright-cli chains find → click → find → ...; past the cap Eurus went silent mid-task.
# ponytail: one fixed cap; a config key if some task ever needs more
MAX_TOOL_STEPS = 20


_CREDENTIALS = {
    "openai": "EURUS_OPENAI_API_KEY",
    "openrouter": "EURUS_OPENROUTER_API_KEY",
    "anthropic": "EURUS_ANTHROPIC_API_KEY",
    "unsloth": "EURUS_UNSLOTH_API_KEY",  # la imprime `unsloth run` al arrancar
}
LOCAL = ("ollama", "unsloth")  # modelos en la Mac: prompt lento la primera vez


def provider_available(provider: str) -> bool:
    """Si el proveedor tiene credenciales, sin construir nada (para fallar antes de lanzar)."""
    if provider == "acp":
        return False  # solo cerebro de voz: ni juez ni etapas ``llm``
    if provider == "openai_oauth":
        return TOKEN_PATH.exists()
    if provider == "ollama":
        return True  # local, sin clave
    key = _CREDENTIALS.get(provider)
    return bool(key and os.environ.get(key))


def _conn_options(provider: str | None):
    """Un modelo local procesa el prompt entero (~30 mil tokens con las tools) antes del primer
    token: en una Mac de 8 GB, más de un minuto. Los 10 s del SDK lo cortaban y cada
    reintento empezaba de cero; sin reintentos, el siguiente turno reusa lo ya procesado."""
    from livekit.agents import APIConnectOptions, SessionConnectOptions

    if provider not in LOCAL:
        return SessionConnectOptions()
    return SessionConnectOptions(llm_conn_options=APIConnectOptions(max_retry=0, timeout=600))


_PRELOADS: set = set()  # referencias: que el recolector no corte la carga en curso


def _preload(url: str, body: dict, headers: dict, model: str, loaded: str | None = None) -> None:
    """Pide al servidor local cargar el modelo; si no responde, el primer turno lo cargará.
    ``loaded``: lista de modelos ya en memoria (como /v1/models); si está ahí, no recarga."""
    import json
    import urllib.request

    from loguru import logger

    request = urllib.request.Request(
        url, json.dumps(body).encode(), {"Content-Type": "application/json", **headers}
    )
    try:
        if loaded:
            listing = urllib.request.urlopen(
                urllib.request.Request(loaded, headers=headers), timeout=10
            )
            if model in {m.get("id") for m in json.load(listing).get("data", [])}:
                logger.info("Local model already loaded | model={}", model)
                return
        urllib.request.urlopen(request, timeout=300).read()
        logger.info("Local model loaded | model={}", model)
    except Exception as exc:  # best effort, in a background task: log it, never raise
        logger.warning("Local model not preloaded | model={} | {!r}", model, exc)


def _start_preload(url: str, body: dict, headers: dict, model: str, loaded=None) -> None:
    """Cargado desde que se elige en la configuración, no en el primer turno."""
    load = asyncio.create_task(asyncio.to_thread(_preload, url, body, headers, model, loaded))
    _PRELOADS.add(load)
    load.add_done_callback(_PRELOADS.discard)


async def build_llm(provider: str, model: str | None = None, acp: dict | None = None):
    """LLM de un proveedor configurado: voz, juez de flujos y etapas ``llm``. ``acp`` son las
    opciones del proveedor: ``pipeline.acp`` (el cerebro de voz ACP) o ``pipeline.unsloth``."""
    if provider == "acp":
        from eurus.adapters.livekit.acp_llm import AcpLLM
        from eurus.config.settings import acp_llm_options

        options = acp_llm_options(acp or {})
        return AcpLLM(profile=options["profile"], model=model, timeout=options["timeout"])
    if provider == "openai_oauth":
        from eurus.adapters.auth.openai_oauth import create_oauth_llm

        return await create_oauth_llm(model)
    if provider == "openai":
        return openai.LLM(
            model=model or "gpt-4.1-mini", api_key=os.environ.get("EURUS_OPENAI_API_KEY")
        )
    if provider == "openrouter":
        # ponytail: OpenRouter habla la API de OpenAI; basta con cambiar base_url y la clave.
        return openai.LLM(
            model=model or "anthropic/claude-haiku-5.5",
            api_key=os.environ["EURUS_OPENROUTER_API_KEY"],
            base_url="https://openrouter.ai/api/v1",
            # Caché automática de Anthropic: el prefijo estable (prompt, tools, historial)
            # se cobra como lectura de caché. Solo aplica si enruta al proveedor Anthropic.
            extra_body={"cache_control": {"type": "ephemeral"}},
        )
    if provider == "ollama":
        # Modelo local (p. ej. el afinado de Eurus) por la API compatible con OpenAI de Ollama.
        # El contexto (num_ctx) va en su Modelfile: esta API no lo acepta por petición.
        model = model or "eurus-qwen3.5"
        base_url = os.environ.get("EURUS_OLLAMA_URL", "http://localhost:11434/v1")
        # keep_alive -1: Ollama no lo descarga a los 5 min y conserva la caché del prompt.
        root = base_url.removesuffix("/").removesuffix("/v1")
        _start_preload(root + "/api/generate", {"model": model, "keep_alive": -1}, {}, model)
        return openai.LLM(
            model=model,
            api_key="ollama",  # Ollama la ignora, pero el cliente exige una
            base_url=base_url,
            reasoning_effort="none",  # sin razonamiento: en voz solo suma latencia
            extra_body={"keep_alive": -1},
        )
    if provider == "unsloth":
        # Servidor de Unsloth Studio (`unsloth run --model ... --api-only`), API como OpenAI.
        # Sirve GGUF (llama.cpp) y MLX; `model` es el id que lista su /v1/models.
        model = model or "LiquidAI/LFM3-1.7B-MLX-4bit"
        base_url = os.environ.get("EURUS_UNSLOTH_URL", "http://127.0.0.1:8888/v1")
        key = os.environ["EURUS_UNSLOTH_API_KEY"]
        # Sin razonamiento (en voz solo suma latencia) y sin las tools propias del servidor
        # (búsqueda, terminal): Eurus ya trae las suyas.
        # `pipeline.unsloth.thinking: true` razona antes de responder: mejor el LFM3 base (su
        # modo recomendado; apagado a veces razona igual y lo mezcla en la respuesta), pero
        # ~20 s más por turno. El servidor separa el razonamiento y Eurus no lo dice.
        thinking = bool((acp or {}).get("thinking", False))
        options = {"enable_thinking": thinking, "enable_tools": False}
        # Si el modelo no está en memoria (la app de Unsloth lo cambió o lo descargó), se carga
        # al elegirlo; sin esto el primer turno falla con «No model loaded».
        root = base_url.removesuffix("/").removesuffix("/v1")
        _start_preload(
            root + "/api/inference/load",
            {"model_path": model},
            {"Authorization": f"Bearer {key}"},
            model,
            loaded=root + "/api/inference/loaded-models",
        )
        return openai.LLM(model=model, api_key=key, base_url=base_url, extra_body=options)
    if provider == "anthropic":
        from livekit.plugins import anthropic
        from livekit.plugins.anthropic import llm as anthropic_llm

        # Eurus duerme minutos entre frases: con los 5 min por defecto, el turno que lo despierta
        # pagaba los ~40 mil tokens del prompt sin caché. Escribir 1 h cuesta el doble, una vez.
        # ponytail: constante del plugin; pasar `ttl` por parámetro cuando LiveKit lo acepte.
        anthropic_llm.CACHE_CONTROL_EPHEMERAL = {"type": "ephemeral", "ttl": "1h"}
        return anthropic.LLM(
            model=model or "claude-haiku-5-5",
            api_key=os.environ["EURUS_ANTHROPIC_API_KEY"],
            caching="ephemeral",  # Mismo prefijo estable cacheado que en la rama OpenRouter.
            # Sin esto el plugin corta en 1024 tokens: el JSON del juez de flujos llegaba
            # incompleto (ilegible) y una etapa llm larga quedaba a medias.
            max_tokens=8192,
            # El esquema estricto convierte un Literal con default (pdf_comments.kind) en
            # {"type": ["string", "null"], "enum": [..., null]} y la API lo rechaza con 400.
            # ponytail: parámetro privado del plugin; quitarlo cuando LiveKit lo corrija.
            _strict_tool_schema=False,
        )
    raise ValueError(f"Proveedor LLM desconocido: {provider}")


async def create_session(
    config: dict, mode: str | None = None, *, interaction: str = "voice"
) -> AgentSession:
    if interaction not in ("voice", "text"):
        raise ValueError("interaction: usa voice o text")
    mode = mode or config.get("voice", {}).get("mode", "realtime")
    if mode == "realtime":
        brain = openai.realtime.RealtimeModel(
            api_key=os.environ.get("EURUS_OPENAI_API_KEY"),
            voice=config.get("llm", {}).get("voice", "cedar"),
            modalities=["text"] if interaction == "text" else ["audio"],
        )
        try:
            session = AgentSession(llm=brain, vad=None, max_tool_steps=MAX_TOOL_STEPS)
        except BaseException:
            await close_components((brain,))
            raise
        session._eurus_components = (brain,)
        return session
    if mode != "pipeline":
        raise ValueError(f"Modo de voz desconocido: {mode}")

    pipeline = config.get("pipeline", {})
    provider = pipeline.get("llm_provider", "openai")
    brain = await build_llm(provider, pipeline.get("llm_model"), pipeline.get(provider))
    if provider in LOCAL and _PRELOADS:  # a turn before the model is in memory would fail
        await asyncio.wait(list(_PRELOADS), timeout=300)
    resources = None
    owned_voice = ()
    try:
        if interaction == "text":
            resources = _deferred(config)
            whisper, speech, detector = resources.stt, resources.tts, resources.vad
        else:
            whisper, speech, detector = await _load_voice(config)
            owned_voice = (whisper, speech, detector)
        # v1-mini is bundled with the SDK and runs in-process; pinning the version keeps a
        # future LIVEKIT_INFERENCE_URL from silently switching turn detection to the cloud.
        mode = pipeline.get("turn_detection", "model")
        if mode == "vad":
            turn_detection = "vad"
        elif mode == "smart_turn":
            from eurus.adapters.audio.smart_turn import SmartTurnDetector

            turn_detection = await asyncio.to_thread(SmartTurnDetector)  # may download ~8 MB
        else:
            turn_detection = inference.TurnDetector(version="v1-mini")
        whisper = await _backlog(whisper, detector, pipeline)
        session = AgentSession(
            stt=whisper,
            llm=brain,
            tts=speech,
            vad=detector,
            max_tool_steps=MAX_TOOL_STEPS,
            conn_options=_conn_options(pipeline.get("llm_provider")),
            turn_handling={
                "turn_detection": turn_detection,
                "interruption": {
                    "mode": "vad",
                    "min_duration": 0.8,
                    # Batch Whisper has no interim text; do not wait for words to interrupt.
                    "min_words": 0,
                    **pipeline.get("interruption", {}),
                },
                # Absent block keeps the SDK defaults (0.5 s minimum after end of speech).
                **({"endpointing": pipeline["endpointing"]} if "endpointing" in pipeline else {}),
                # An ACP agent runs one turn at a time and a cut one is slow to close: a guessed
                # reply would only block the real one (`host ACP: busy`).
                **(
                    {"preemptive_generation": {"enabled": False}}
                    if pipeline.get("llm_provider") == "acp"
                    else {}
                ),
            },
        )
        session._eurus_voice = resources
        session._eurus_components = (brain,) if resources else (brain, *owned_voice)
        return session
    except BaseException:
        if resources is not None:
            await resources.aclose()
        await close_components((brain, *owned_voice))
        raise


def _deferred(config: dict):
    from eurus.adapters.livekit.deferred_voice import VoiceResources

    pipeline = config.get("pipeline", {})
    return VoiceResources(
        lambda: _load_voice(config),
        tts_streaming=pipeline.get("tts_provider") in ("pocket_tts", "phonon", "macos_tts"),
        stt_streaming=pipeline.get("stt_provider", "mlx_whisper")
        in ("nemotron", "elevenlabs", "macos_stt", "whisperlivekit"),
    )


async def _backlog(whisper, detector, pipeline: dict, previous=None):
    """Batch STT (no interim text) listens behind the VAD: asleep/muted no backlog.
    `previous` hands over its policy. The voiceprint is not here: it reads the session audio
    whatever the STT (`SessionRuntime.attach_speaker`)."""
    if not isinstance(whisper, stt.STT) or whisper.capabilities.streaming:
        return whisper
    from eurus.adapters.livekit.stt_backlog import BacklogSTT

    backlog = BacklogSTT(stt=whisper, vad=detector)
    if isinstance(previous, BacklogSTT):
        backlog.policy = previous.policy
    return backlog


async def swap_voice(session, config: dict) -> None:
    """A new `pipeline.stt_provider`/`tts_provider`: close the running voice (its local models
    leave memory) and only then load the configured one into the live pipeline."""
    agent = session.current_agent
    resources = session.__dict__.get("_eurus_voice")
    if resources is not None:  # text mode: loaded on demand, so the next use loads the new one
        await resources.aclose()
        resources = session._eurus_voice = _deferred(config)
        whisper, speech, detector = resources.stt, resources.tts, resources.vad
    else:
        brain, *old = session.__dict__.get("_eurus_components", ())
        session._eurus_components = (brain,)
        await close_components(old)
        whisper, speech, detector = await _load_voice(config)
        whisper = await _backlog(
            whisper, detector, config.get("pipeline", {}), old[0] if old else None
        )
        session._eurus_components = (brain, whisper, speech, detector)
    # ponytail: the session keeps its own copies (`session.stt/tts/vad`, read by the reader
    # and the backlog wiring) with no public setter.
    session._stt, session._tts, session._vad = whisper, speech, detector
    agent.update_options(stt=whisper, tts=speech, vad=detector)


async def _load_voice(config: dict):
    pipeline = config.get("pipeline", {})
    acquired = []
    try:
        tts_provider = pipeline.get("tts_provider", "openai")
        if tts_provider == "elevenlabs":
            from livekit.plugins import elevenlabs

            api_key = os.getenv("EURUS_ELEVENLABS_API_KEY")
            if not api_key:
                raise RuntimeError(
                    "Configura EURUS_ELEVENLABS_API_KEY en .env para usar ElevenLabs"
                )
            speech = elevenlabs.TTS(
                api_key=api_key,
                encoding="pcm_24000",
                voice_id=pipeline.get("elevenlabs", {}).get("voice_id"),
                model=pipeline.get("elevenlabs", {}).get("model", "eleven_flash_v2_5"),
            )
        elif tts_provider == "phonon":
            from eurus.adapters.audio.phonon import PhononTTS

            speech = PhononTTS(**pipeline.get("phonon", {}))
            reading = config.get("reading") or {}
            speech.reading_voice = reading.get("voice")
            speech.reading_voice_path = reading.get("voice_path")
            acquired.append(speech)
            await speech.load()
        elif tts_provider == "pocket_tts":
            from eurus.adapters.audio.pocket_tts import PocketTTS

            speech = PocketTTS(**pipeline.get("pocket_tts", {}))
            acquired.append(speech)
            await speech.load()
        elif tts_provider == "macos_tts":
            from eurus.adapters.audio.macos_tts import MacosTTS

            speech = MacosTTS(**pipeline.get("macos_tts", {}))
            acquired.append(speech)
            await speech.load()
        elif tts_provider == "kokoro":
            from eurus.adapters.audio.kokoro import LocalKokoroTTS

            speech = LocalKokoroTTS(**pipeline.get("kokoro", {}))
            acquired.append(speech)
            await speech.load()
        elif tts_provider == "openai":
            speech = openai.TTS(
                api_key=os.environ.get("EURUS_OPENAI_API_KEY"),
                model=pipeline.get("tts_model", "gpt-4o-mini-tts"),
                voice=pipeline.get("tts_voice", "coral"),
            )
        else:
            raise ValueError(f"Proveedor TTS desconocido: {tts_provider}")
        if speech not in acquired:
            acquired.append(speech)
        stt_provider = pipeline.get("stt_provider", "mlx_whisper")
        if stt_provider == "nemotron":
            from eurus.adapters.audio.nemotron import LocalNemotronSTT

            whisper = LocalNemotronSTT(manage_server=True, **pipeline.get("nemotron", {}))
        elif stt_provider == "whisperlivekit":
            from eurus.adapters.audio.whisperlivekit import WhisperLiveKitSTT

            # Server started by hand (docs/whisperlivekit-stt.md); load() checks its model.
            whisper = WhisperLiveKitSTT(**pipeline.get("whisperlivekit", {}))
        elif stt_provider == "macos_stt":
            from eurus.adapters.audio.macos_stt import MacosSTT

            whisper = MacosSTT(**pipeline.get("macos_stt", {}))
        elif stt_provider == "mlx_whisper":
            from eurus.adapters.audio.mlx_whisper import MlxWhisperSTT

            whisper = MlxWhisperSTT(**pipeline.get("mlx_whisper", {}))
        elif stt_provider == "elevenlabs":
            from livekit.plugins import elevenlabs

            from eurus.adapters.audio.mlx_whisper import vocabulary_terms

            # Cloud: nothing loads locally. Commits stay manual: Eurus' VAD ends the turn.
            options = pipeline.get("elevenlabs_stt", {})
            # Realtime caps keyterms at 50, each up to 50 chars; newest VOCABULARY.md terms win.
            # ponytail: read once per session; VOCABULARY.md edits apply on the next restart.
            terms = [t for t in vocabulary_terms() if len(t) <= 50][-50:]
            whisper = elevenlabs.STT(
                api_key=os.environ["EURUS_ELEVENLABS_API_KEY"],
                model=options.get("model", "scribe_v2_realtime"),
                language_code=options.get("language", "es"),
                **({"keyterms": terms} if terms else {}),
            )
        else:
            raise ValueError(
                "pipeline.stt_provider: usa mlx_whisper, nemotron, macos_stt, elevenlabs "
                "o whisperlivekit"
            )
        # Download/load before opening the microphone; inference never blocks the UI loop.
        acquired.append(whisper)
        if hasattr(whisper, "load"):
            await whisper.load()
        detector = inference.VAD(
            **{
                "activation_threshold": 0.7,
                "min_speech_duration": 0.18,
                "min_silence_duration": 0.45,
                "prefix_padding_duration": 0.5,
                **pipeline.get("vad", {}),
            }
        )
        return whisper, speech, detector
    except BaseException:
        await close_components(acquired)
        raise
