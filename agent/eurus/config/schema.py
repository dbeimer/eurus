"""The settings Eurus publishes to the client (design D2): one `Field` per editable key.

Everything in `config.yaml` is either listed here or lives under a read-only section; the
coverage test in `tests/config/test_schema.py` enforces it, so adding a key means describing
it. Read-only sections are published from their current values (never `headers_from_env`
or `env`) so the client can show them but not change them.
"""

from dataclasses import dataclass
from typing import Any

from eurus.config.settings import (
    ENDPOINTING_MODES,
    LLM_PROVIDERS,
    MACOS_STT_MODELS,
    MLX_WHISPER_MODELS,
    PHONON_LANGUAGES,
    PHONON_MODELS,
    POCKET_CPU_THREADS,
    POCKET_LANGUAGES,
    POCKET_MODELS,
    RIGHT_CONTEXTS,
    STT_PROVIDERS,
    TTS_PROVIDERS,
    TURN_DETECTION_MODES,
    VOICE_MODES,
)

# text | number | integer | boolean | choice | list (of text)


@dataclass(frozen=True)
class Field:
    path: str
    type: str
    section: str
    description: str
    apply: str = "session"  # "live" takes effect now; "session" on the next room session
    choices: tuple | None = None
    min: float | None = None
    max: float | None = None
    readonly: bool = False
    # Only used when every (path, value) holds: the engine it configures, the mode it needs.
    when: tuple[tuple[str, Any], ...] = ()

    def to_json(self) -> dict:
        data = {
            "path": self.path,
            "type": self.type,
            "section": self.section,
            "description": self.description,
            "apply": self.apply,
            "readonly": self.readonly,
        }
        if self.choices is not None:
            data["choices"] = list(self.choices)
        if self.min is not None:
            data["min"] = self.min
        if self.max is not None:
            data["max"] = self.max
        if self.when:
            data["when"] = dict(self.when)
        return data


# Sections published only for display: lists of maps, process launchers, log files, and the
# per-model context table (keys are model names, not a fixed schema).
READONLY_SECTIONS = (
    "mcp",
    "mailbox",
    "logging",
    "context_windows",
    "tool_contexts",
    "tool_scripts",
)
# Keys never published, under any section (credential references).
HIDDEN_KEYS = ("headers_from_env", "env", "headers")

_PATH = "Ruta local; se cambia en config.yaml."
_VOICE = "Archivo de la voz; sigue a la voz elegida."


def _f(path, type_, section, description, **kw) -> Field:
    return Field(path, type_, section, description, **kw)


def _ro(path, section, description, type_="text", **kw) -> Field:
    return Field(path, type_, section, description, readonly=True, **kw)


PIPELINE = (("voice.mode", "pipeline"),)
REALTIME = (("voice.mode", "realtime"),)
WAKE = (("pipeline.wake_word.enabled", True),)


def _stt(name: str) -> tuple:
    return (*PIPELINE, ("pipeline.stt_provider", name))


def _tts(name: str) -> tuple:
    return (*PIPELINE, ("pipeline.tts_provider", name))


STT, TTS, LLM = "Reconocimiento (STT)", "Síntesis de voz (TTS)", "Modelo (LLM)"


FIELDS: tuple[Field, ...] = (
    # Modo y etapas del pipeline: se cargan al abrir la sesión.
    _f(
        "voice.mode",
        "choice",
        "Modo de voz",
        "pipeline: STT → LLM → TTS por separado; realtime: un solo modelo de voz.",
        choices=VOICE_MODES,
    ),
    _f(
        "pipeline.stt_provider",
        "choice",
        STT,
        "Convierte tu voz en texto. Debajo, los ajustes del motor elegido.",
        choices=STT_PROVIDERS,
        when=PIPELINE,
        apply="live",
    ),
    _f("pipeline.llm_provider", "choice", LLM, "Proveedor.", choices=LLM_PROVIDERS, when=PIPELINE),
    _f("pipeline.llm_model", "text", LLM, "Nombre del modelo de lenguaje.", when=PIPELINE),
    _f(
        "pipeline.acp.profile",
        "text",
        LLM,
        "Perfil de agente del host ACP (id o nombre).",
        when=(*PIPELINE, ("pipeline.llm_provider", "acp")),
    ),
    _f(
        "pipeline.acp.timeout",
        "number",
        LLM,
        "Segundos de espera al primer evento del agente.",
        min=1,
        when=(*PIPELINE, ("pipeline.llm_provider", "acp")),
    ),
    _f(
        "pipeline.unsloth.thinking",
        "boolean",
        LLM,
        "Razona antes de responder: mejor calidad, más espera.",
        when=(*PIPELINE, ("pipeline.llm_provider", "unsloth")),
    ),
    _ro(
        "pipeline.unsloth.tools",
        LLM,
        "Únicas tools que ve el modelo local; se cambian en config.yaml.",
        "list",
    ),
    _f(
        "pipeline.tts_provider",
        "choice",
        TTS,
        "Convierte la respuesta en voz. Debajo, los ajustes del motor elegido.",
        choices=TTS_PROVIDERS,
        when=PIPELINE,
        apply="live",
    ),
    _f("llm.provider", "text", "Realtime", "Proveedor del modo realtime.", when=REALTIME),
    _f("llm.model", "text", "Realtime", "Modelo del modo realtime.", when=REALTIME),
    _f("llm.voice", "text", "Realtime", "Voz del modo realtime.", when=REALTIME),
    # Turnos
    _f(
        "pipeline.turn_detection",
        "choice",
        "Turnos",
        "Fin de turno: modelo de audio de LiveKit (model), Smart Turn v3 o solo silencio (vad).",
        choices=TURN_DETECTION_MODES,
    ),
    _f(
        "pipeline.endpointing.mode",
        "choice",
        "Turnos",
        "Espera fija o adaptada a tus pausas.",
        apply="live",
        choices=ENDPOINTING_MODES,
    ),
    _f(
        "pipeline.endpointing.min_delay",
        "number",
        "Turnos",
        "Segundos de espera cuando el turno parece completo.",
        apply="live",
        min=0.05,
        max=10,
    ),
    _f(
        "pipeline.endpointing.max_delay",
        "number",
        "Turnos",
        "Segundos de espera cuando pareces a media frase.",
        apply="live",
        min=0.05,
        max=10,
    ),
    _f(
        "pipeline.vad.activation_threshold",
        "number",
        "Turnos",
        "Umbral de voz; más alto, menos sensible al ruido.",
        min=0,
        max=1,
    ),
    _f(
        "pipeline.vad.min_speech_duration",
        "number",
        "Turnos",
        "Segundos de voz para abrir un turno.",
        min=0,
        max=5,
    ),
    _f(
        "pipeline.vad.min_silence_duration",
        "number",
        "Turnos",
        "Segundos de silencio que cierran una frase.",
        min=0,
        max=5,
    ),
    _f(
        "pipeline.vad.prefix_padding_duration",
        "number",
        "Turnos",
        "Segundos conservados antes del inicio de la voz.",
        min=0,
        max=5,
    ),
    _f(
        "pipeline.interruption.min_duration",
        "number",
        "Turnos",
        "Segundos de voz seguida para interrumpir a Eurus.",
        min=0,
        max=5,
    ),
    _f(
        "pipeline.interruption.min_words",
        "integer",
        "Turnos",
        "Palabras necesarias para interrumpir.",
        min=0,
        max=20,
    ),
    # Palabra de activación (docs/wake-word.md)
    _f("pipeline.wake_word.enabled", "boolean", "Activación", "Eurus duerme hasta oír su nombre."),
    _ro("pipeline.wake_word.model_path", "Activación", _PATH, when=WAKE),
    _f(
        "pipeline.wake_word.threshold",
        "number",
        "Activación",
        "Confianza mínima del detector (0-1).",
        min=0,
        max=1,
        when=WAKE,
    ),
    _f(
        "pipeline.wake_word.sleep_after_seconds",
        "number",
        "Activación",
        "Segundos sin hablar antes de dormirse.",
        min=1,
        max=3600,
        when=WAKE,
    ),
    _f(
        "pipeline.wake_word.reply_window_seconds",
        "number",
        "Activación",
        "Segundos para responder a una pregunta de Eurus sin decir su nombre.",
        min=1,
        max=300,
        when=WAKE,
    ),
    # STT
    _f(
        "pipeline.nemotron.base_url",
        "text",
        STT,
        "Servidor local (HTTP en loopback).",
        when=_stt("nemotron"),
    ),
    _f(
        "pipeline.nemotron.language",
        "text",
        STT,
        "Idioma, por ejemplo es-ES o auto.",
        when=_stt("nemotron"),
    ),
    _f(
        "pipeline.nemotron.timeout_seconds",
        "number",
        STT,
        "Tiempo máximo por petición.",
        min=1,
        max=300,
        when=_stt("nemotron"),
    ),
    _f(
        "pipeline.nemotron.right_context",
        "choice",
        STT,
        "Anticipación en tramos de 80 ms; -1 es el máximo.",
        choices=RIGHT_CONTEXTS,
        when=_stt("nemotron"),
    ),
    _f(
        "pipeline.nemotron.hotword_boost",
        "number",
        STT,
        "Peso del vocabulario propio; 0 no envía nada.",
        min=0,
        max=100,
        when=_stt("nemotron"),
    ),
    _f(
        "pipeline.whisperlivekit.base_url",
        "text",
        STT,
        "Servidor WhisperLiveKit (HTTP en loopback).",
        when=_stt("whisperlivekit"),
    ),
    _f(
        "pipeline.whisperlivekit.language",
        "text",
        STT,
        "Idioma, por ejemplo es.",
        when=_stt("whisperlivekit"),
    ),
    _ro(
        "pipeline.whisperlivekit.model",
        STT,
        "Modelo con el que arrancaste el servidor; se cambia en config.yaml.",
        when=_stt("whisperlivekit"),
    ),
    _ro(
        "pipeline.whisperlivekit.backend",
        STT,
        "Backend con el que arrancaste el servidor; se cambia en config.yaml.",
        when=_stt("whisperlivekit"),
    ),
    _f(
        "pipeline.whisperlivekit.prompt",
        "text",
        STT,
        "Contexto inicial; se le suman los términos de VOCABULARY.md.",
        when=_stt("whisperlivekit"),
    ),
    _f(
        "pipeline.whisperlivekit.timeout_seconds",
        "number",
        STT,
        "Tiempo máximo para cerrar una frase.",
        min=1,
        max=300,
        when=_stt("whisperlivekit"),
    ),
    _f(
        "pipeline.mlx_whisper.model",
        "choice",
        STT,
        "Tamaño del modelo.",
        choices=MLX_WHISPER_MODELS,
        when=_stt("mlx_whisper"),
    ),
    _f(
        "pipeline.mlx_whisper.language",
        "text",
        STT,
        "Idioma (es) o auto.",
        when=_stt("mlx_whisper"),
    ),
    _f(
        "pipeline.mlx_whisper.prompt",
        "text",
        STT,
        "Contexto inicial para la transcripción.",
        when=_stt("mlx_whisper"),
    ),
    _ro("pipeline.mlx_whisper.download_root", STT, _PATH, when=_stt("mlx_whisper")),
    # TTS
    _f(
        "pipeline.phonon.model",
        "choice",
        TTS,
        "Modelo.",
        choices=PHONON_MODELS,
        when=_tts("phonon"),
    ),
    _f(
        "pipeline.phonon.language",
        "choice",
        TTS,
        "Idioma.",
        choices=PHONON_LANGUAGES,
        when=_tts("phonon"),
    ),
    _f(
        "pipeline.phonon.voice",
        "text",
        TTS,
        "Voz (archivos de storage/models/phonon-voices).",
        when=_tts("phonon"),
    ),
    _ro("pipeline.phonon.voice_path", TTS, _VOICE, when=_tts("phonon")),
    _ro("pipeline.phonon.model_path", TTS, _PATH, when=_tts("phonon")),
    _f(
        "pipeline.phonon.segment_chars",
        "integer",
        TTS,
        "Caracteres por tramo sintetizado.",
        min=16,
        max=120,
        when=_tts("phonon"),
    ),
    _f(
        "pipeline.phonon.segment_timeout_ms",
        "number",
        TTS,
        "Milisegundos sin tokens antes de cortar un tramo.",
        min=1,
        max=1000,
        when=_tts("phonon"),
    ),
    _f(
        "pipeline.pocket_tts.language",
        "choice",
        TTS,
        "Idioma.",
        choices=POCKET_LANGUAGES,
        when=_tts("pocket_tts"),
    ),
    _f(
        "pipeline.pocket_tts.model",
        "choice",
        TTS,
        "Modelo.",
        choices=POCKET_MODELS,
        when=_tts("pocket_tts"),
    ),
    _f(
        "pipeline.pocket_tts.voice",
        "text",
        TTS,
        "Voz (lola en español, alba en inglés).",
        when=_tts("pocket_tts"),
    ),
    _f(
        "pipeline.pocket_tts.quantize",
        "boolean",
        TTS,
        "Pesos cuantizados.",
        when=_tts("pocket_tts"),
    ),
    _f(
        "pipeline.pocket_tts.cpu_threads",
        "choice",
        TTS,
        "Hilos de CPU.",
        choices=POCKET_CPU_THREADS,
        when=_tts("pocket_tts"),
    ),
    _f(
        "pipeline.pocket_tts.segment_chars",
        "integer",
        TTS,
        "Caracteres por tramo sintetizado.",
        min=16,
        max=120,
        when=_tts("pocket_tts"),
    ),
    _f(
        "pipeline.pocket_tts.segment_timeout_ms",
        "number",
        TTS,
        "Milisegundos sin tokens antes de cortar un tramo.",
        min=1,
        max=1000,
        when=_tts("pocket_tts"),
    ),
    _ro(
        "pipeline.pocket_tts.binary_path",
        TTS,
        "Binario; se cambia en config.yaml.",
        when=_tts("pocket_tts"),
    ),
    _ro("pipeline.pocket_tts.cache_dir", TTS, _PATH, when=_tts("pocket_tts")),
    _ro(
        "pipeline.macos_stt.binary_path",
        STT,
        "Helper; se cambia en config.yaml.",
        when=_stt("macos_stt"),
    ),
    _f(
        "pipeline.macos_stt.locale",
        "text",
        STT,
        "Idioma, por ejemplo es-MX.",
        when=_stt("macos_stt"),
    ),
    _f(
        "pipeline.macos_stt.model",
        "choice",
        STT,
        "dictation admite vocabulario propio; transcriber es el modelo nuevo, sin vocabulario.",
        choices=MACOS_STT_MODELS,
        when=_stt("macos_stt"),
    ),
    _f(
        "pipeline.macos_stt.startup_timeout_seconds",
        "number",
        STT,
        "Tiempo máximo de arranque del helper.",
        min=1,
        max=600,
        when=_stt("macos_stt"),
    ),
    _f(
        "pipeline.macos_tts.voice",
        "text",
        TTS,
        "Voz (por prefijo, p. ej. Paulina).",
        when=_tts("macos_tts"),
    ),
    _f("pipeline.macos_tts.language", "text", TTS, "Idioma de respaldo.", when=_tts("macos_tts")),
    _f(
        "pipeline.macos_tts.rate",
        "number",
        TTS,
        "Velocidad (0.5 neutra).",
        min=0,
        max=1,
        when=_tts("macos_tts"),
    ),
    _f(
        "pipeline.macos_tts.pitch",
        "number",
        TTS,
        "Tono.",
        min=0.5,
        max=2,
        when=_tts("macos_tts"),
    ),
    _f(
        "pipeline.macos_tts.segment_chars",
        "integer",
        TTS,
        "Caracteres por tramo sintetizado.",
        min=16,
        max=120,
        when=_tts("macos_tts"),
    ),
    _f(
        "pipeline.macos_tts.segment_timeout_ms",
        "number",
        TTS,
        "Milisegundos sin tokens antes de cortar un tramo.",
        min=1,
        max=1000,
        when=_tts("macos_tts"),
    ),
    _f("pipeline.kokoro.voice", "text", TTS, "Voz.", when=_tts("kokoro")),
    _f("pipeline.kokoro.language", "text", TTS, "Idioma.", when=_tts("kokoro")),
    _f("pipeline.kokoro.speed", "number", TTS, "Velocidad.", min=0.5, max=2, when=_tts("kokoro")),
    _f(
        "pipeline.kokoro.cpu_threads",
        "integer",
        TTS,
        "Hilos de CPU.",
        min=1,
        max=16,
        when=_tts("kokoro"),
    ),
    _ro("pipeline.kokoro.download_root", TTS, _PATH, when=_tts("kokoro")),
    _f(
        "pipeline.elevenlabs.voice_id",
        "text",
        TTS,
        "Identificador de la voz.",
        when=_tts("elevenlabs"),
    ),
    _f("pipeline.elevenlabs.model", "text", TTS, "Modelo.", when=_tts("elevenlabs")),
    _f("pipeline.tts_model", "text", TTS, "Modelo.", when=_tts("openai")),
    _f("pipeline.tts_voice", "text", TTS, "Voz.", when=_tts("openai")),
    # Puente de voz
    _f(
        "bridge.name",
        "text",
        "Puente",
        "Nombre con el que te diriges a Eurus en puente.",
        apply="live",
    ),
    _f("bridge.aliases", "list", "Puente", "Otras formas de decir el nombre.", apply="live"),
    _f(
        "bridge.fuzzy_threshold",
        "number",
        "Puente",
        "Parecido (0-1) para contar como el nombre.",
        apply="live",
        min=0,
        max=1,
    ),
    _f(
        "bridge.spoken_cap",
        "integer",
        "Puente",
        "Caracteres hablados por respuesta del agente.",
        apply="live",
        min=1,
        max=5000,
    ),
    _f("bridge.phrases.enter", "text", "Puente", "Frase al entrar en puente.", apply="live"),
    _f("bridge.phrases.exit", "text", "Puente", "Frase al salir del puente.", apply="live"),
    _f(
        "bridge.phrases.queued",
        "text",
        "Puente",
        "Frase cuando el agente está ocupado.",
        apply="live",
    ),
    _f(
        "bridge.phrases.empty",
        "text",
        "Puente",
        "Frase cuando el agente termina sin mensaje.",
        apply="live",
    ),
    _f(
        "bridge.phrases.more",
        "text",
        "Puente",
        "Frase cuando hay más detalle disponible.",
        apply="live",
    ),
    # Agentes de código
    _f(
        "code_agents.auto_reply",
        "boolean",
        "Agentes de código",
        "Responder al agente por su cuenta.",
        apply="live",
    ),
    _f(
        "code_agents.auto_reply_limit",
        "integer",
        "Agentes de código",
        "Respuestas seguidas sin que hables.",
        apply="live",
        min=1,
        max=50,
    ),
    _ro(
        "code_agents.trusted_commands",
        "Agentes de código",
        "Comandos que se aprueban sin preguntar; se cambian en config.yaml.",
        "list",
    ),
    # Conversación
    _f(
        "conversation.resume_limit",
        "integer",
        "Conversación",
        "Mensajes restaurados al reanudar.",
        apply="live",
        min=1,
        max=1000,
    ),
    _f(
        "conversation.context_max_bytes",
        "integer",
        "Conversación",
        "Tamaño máximo del archivo de contexto de cada conversación, en bytes.",
        apply="live",
        min=512,
        max=1_000_000,
    ),
    _f(
        "conversation.context_keep",
        "integer",
        "Conversación",
        "Archivos de contexto de conversación que se conservan; 0 no guarda ninguno.",
        apply="live",
        min=0,
        max=1000,
    ),
    _f(
        "conversation.context_window",
        "integer",
        "Conversación",
        "Últimos mensajes que lee el resumen de una conversación larga.",
        apply="live",
        min=1,
        max=1000,
    ),
    _ro("conversation.transcript", "Conversación", _PATH),
    _ro("conversation.context_dir", "Conversación", _PATH),
    # Pantalla y archivos
    _f(
        "screen.width",
        "integer",
        "Pantalla",
        "Ancho del fotograma enviado al modelo.",
        apply="live",
        min=320,
        max=4096,
    ),
    _f(
        "files.roots",
        "list",
        "Archivos",
        "Carpetas desde las que Eurus puede leer archivos.",
        apply="live",
    ),
    _f(
        "files.max_file_mb",
        "number",
        "Archivos",
        "Tamaño máximo por archivo (MB).",
        apply="live",
        min=0.1,
        max=500,
    ),
    _f(
        "files.max_image_side",
        "integer",
        "Archivos",
        "Lado mayor de una imagen (px).",
        apply="live",
        min=256,
        max=8192,
    ),
    # Proyectos
    _f(
        "projects.dir",
        "text",
        "Proyectos",
        "Carpeta de las fichas de proyectos y metas (Markdown; relativa al repositorio).",
    ),
    # Búsqueda web
    _f(
        "web_search.model",
        "text",
        "Búsqueda web",
        "Modelo de Claude que busca (server tool de Anthropic); "
        "sin EURUS_ANTHROPIC_API_KEY, DuckDuckGo.",
    ),
    _f(
        "web_search.max_uses",
        "integer",
        "Búsqueda web",
        "Búsquedas máximas por consulta.",
        min=1,
        max=10,
    ),
    _f(
        "web_search.effort",
        "text",
        "Búsqueda web",
        "Esfuerzo del modelo al buscar.",
        choices=("low", "medium", "high"),
    ),
    _f(
        "web_search.country",
        "text",
        "Búsqueda web",
        "País para localizar los resultados (ISO de dos letras, p. ej. PE); vacío = sin país.",
    ),
    # Lectura
    _f(
        "reading.max_file_mb",
        "number",
        "Lectura",
        "Tamaño máximo del documento (MB).",
        apply="live",
        min=0.1,
        max=100,
    ),
    _f(
        "reading.lead_seconds",
        "number",
        "Lectura",
        "Audio sintetizado por adelantado.",
        apply="live",
        min=0.1,
        max=30,
    ),
    _f(
        "reading.resume_delay_seconds",
        "number",
        "Lectura",
        "Silencio tras tu turno antes de seguir.",
        apply="live",
        min=0.1,
        max=30,
    ),
    _f(
        "reading.auto_resume",
        "boolean",
        "Lectura",
        "Seguir solo tras una interrupción.",
        apply="live",
    ),
    _f("reading.voice", "text", "Lectura", "Voz propia de lectura (Phonon)."),
    _ro("reading.voice_path", "Lectura", _VOICE),
)

BY_PATH: dict[str, Field] = {f.path: f for f in FIELDS}


def readonly_section(path: str) -> bool:
    return any(path == s or path.startswith(s + ".") for s in READONLY_SECTIONS)


def leaves(data: Any, prefix: str = "") -> list[tuple[str, Any]]:
    """Every scalar or list under `data`, as (dotted path, value), skipping hidden keys."""
    if not isinstance(data, dict):
        return [(prefix, data)]
    out = []
    for key, value in data.items():
        if key in HIDDEN_KEYS:
            continue
        path = f"{prefix}.{key}" if prefix else str(key)
        out.extend(leaves(value, path))
    return out


def readonly_fields(data: dict) -> list[Field]:
    """Display-only entries for the read-only sections, from their current values."""
    out = []
    for section in READONLY_SECTIONS:
        if section not in data:
            continue
        for path, value in leaves(data[section], section):
            type_ = (
                "list"
                if isinstance(value, list)
                else "boolean"
                if isinstance(value, bool)
                else "text"
            )
            out.append(
                Field(
                    path, type_, section, "Solo lectura; se cambia en config.yaml.", readonly=True
                )
            )
    return out
