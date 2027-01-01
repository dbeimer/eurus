"""Load and validate settings explicitly, without printing supplied values."""

import math
import os
import re
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from eurus.config.mcp import ServerConfig, parse_servers
from eurus.config.paths import CONFIG_PATH, PROJECT_DIR, package_path, project_path
from eurus.config.reasoning import EFFORTS, VERBOSITIES


class ConfigurationError(ValueError):
    """An actionable configuration error containing keys, never secret values."""


MLX_WHISPER_MODELS = (
    "tiny",
    "base",
    "small",
    "medium",
    "large-v3",
    "large-v3-turbo",
    "large-v3-turbo-8bit",
)
# Choices shared by validation and the published schema (eurus/config/schema.py).
VOICE_MODES = ("realtime", "pipeline")
STT_PROVIDERS = ("mlx_whisper", "elevenlabs", "macos_stt")
TTS_PROVIDERS = ("elevenlabs", "phonon", "macos_tts")
LLM_PROVIDERS = ("openai", "openrouter", "anthropic", "ollama", "acp")
# `acp` (a code agent of the ACP host) is only the voice brain: no judge nor `llm` stage.
JUDGE_PROVIDERS = tuple(p for p in LLM_PROVIDERS if p != "acp")
TURN_DETECTION_MODES = ("model", "smart_turn", "vad")
ENDPOINTING_MODES = ("fixed", "dynamic")
PHONON_LANGUAGES = ("en", "fr", "de", "es", "pt")
PHONON_MODELS = ("multilingual", "spanish")
MACOS_STT_MODELS = ("dictation", "transcriber")


def mlx_whisper_options(value: Any) -> dict:
    """Validate MLX Whisper options without importing the optional Metal runtime."""
    # prompt: Whisper initial_prompt; biases spelling of our proper nouns.
    options = {
        "model": "small",
        "download_root": "storage/models/whisper-mlx",
        "language": "es",
        "prompt": "",
    }
    supplied = _mapping(value, "pipeline.mlx_whisper")
    if supplied.keys() - options.keys():
        raise ConfigurationError("pipeline.mlx_whisper: clave desconocida")
    options.update(supplied)
    _choice(options["model"], "pipeline.mlx_whisper.model", MLX_WHISPER_MODELS)
    language = options["language"]
    if not isinstance(language, str) or not re.fullmatch(r"auto|[a-z]{2}", language):
        raise ConfigurationError("pipeline.mlx_whisper.language: usa un código como es o auto")
    root = options["download_root"]
    if not isinstance(root, str) or not root.strip():
        raise ConfigurationError("pipeline.mlx_whisper.download_root: se requiere una ruta")
    # Whisper keeps only the last ~224 prompt tokens; longer text is silently cut.
    if not isinstance(options["prompt"], str) or len(options["prompt"]) > 500:
        raise ConfigurationError(
            "pipeline.mlx_whisper.prompt: usa un texto de hasta 500 caracteres"
        )
    return options


SEGMENT_DEFAULTS = {"segment_chars": 120, "segment_timeout_ms": 150}


def _segment_options(options: dict, provider: str) -> dict:
    """Validate the incremental TTS cut sizes shared by every local streaming provider."""
    options = SEGMENT_DEFAULTS | options
    if type(options["segment_chars"]) is not int or not 16 <= options["segment_chars"] <= 120:
        raise ConfigurationError(f"pipeline.{provider}.segment_chars: usa un entero entre 16 y 120")
    timeout = options["segment_timeout_ms"]
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 1 <= timeout <= 1000:
        raise ConfigurationError(
            f"pipeline.{provider}.segment_timeout_ms: usa un número entre 1 y 1000"
        )
    return options


def acp_llm_options(value: Any) -> dict:
    defaults = {"profile": "Claude Code", "verbosity": None, "timeout": 30}
    options = {**defaults, **_mapping(value, "pipeline.acp")}
    if options.keys() - defaults.keys():
        raise ConfigurationError("pipeline.acp: clave desconocida")
    if not isinstance(options["profile"], str) or not options["profile"].strip():
        raise ConfigurationError("pipeline.acp.profile: usa el id o el nombre de un perfil")
    if options["verbosity"] is not None:
        _choice(options["verbosity"], "pipeline.acp.verbosity", VERBOSITIES)
    timeout = options["timeout"]
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
        raise ConfigurationError("pipeline.acp.timeout: usa un número positivo de segundos")
    return options


def endpointing_options(value: Any) -> dict:
    """Validate the turn-commit wait applied after the VAD end-of-speech event."""
    options = dict(_mapping(value, "pipeline.endpointing"))
    if options.keys() - {"min_delay", "max_delay", "mode"}:
        raise ConfigurationError("pipeline.endpointing: clave desconocida")
    if "mode" in options:
        _choice(options["mode"], "pipeline.endpointing.mode", ENDPOINTING_MODES)
    for key in ("min_delay", "max_delay"):
        delay = options.get(key)
        if delay is None:
            continue
        if type(delay) not in (int, float) or not math.isfinite(delay) or delay <= 0:
            raise ConfigurationError(f"pipeline.endpointing.{key}: usa un número positivo finito")
    if (
        "min_delay" in options
        and "max_delay" in options
        and options["max_delay"] < options["min_delay"]
    ):
        raise ConfigurationError("pipeline.endpointing.max_delay: no puede ser menor que min_delay")
    return options


def phonon_options(value: Any) -> dict:
    """Validate Phonon options without importing the optional inference runtime."""
    options = dict(_mapping(value, "pipeline.phonon"))
    known = {"language", "voice", "model_path", "voice_path", "model"} | SEGMENT_DEFAULTS.keys()
    if options.keys() - known:
        raise ConfigurationError("pipeline.phonon: clave desconocida")
    options = _segment_options(options, "phonon")
    options.setdefault("language", "es")
    _choice(options["language"], "pipeline.phonon.language", PHONON_LANGUAGES)
    if "model" in options:
        _choice(options["model"], "pipeline.phonon.model", PHONON_MODELS)
    if options.get("model") == "spanish" and options["language"] != "es":
        raise ConfigurationError("pipeline.phonon.language: el modelo español requiere es")
    for key in ("voice", "model_path", "voice_path"):
        if key in options and (not isinstance(options[key], str) or not options[key].strip()):
            raise ConfigurationError(f"pipeline.phonon.{key}: se requiere texto no vacío")
    if "voice_path" in options and not options.get("voice"):
        raise ConfigurationError("pipeline.phonon.voice_path: requiere voice con un nombre")
    return options


def macos_stt_options(value: Any) -> dict:
    """Validate the native macOS STT helper options without touching the binary."""
    options = {
        "binary_path": "storage/bin/stt-helper",
        "locale": "es-MX",
        "model": "dictation",
        "vocabulary": [],
        "startup_timeout_seconds": 30,
    }
    supplied = _mapping(value, "pipeline.macos_stt")
    if supplied.keys() - options.keys():
        raise ConfigurationError("pipeline.macos_stt: clave desconocida")
    options.update(supplied)
    if not isinstance(options["binary_path"], str) or not options["binary_path"].strip():
        raise ConfigurationError("pipeline.macos_stt.binary_path: se requiere una ruta")
    locale = options["locale"]
    if not isinstance(locale, str) or not re.fullmatch(r"[a-z]{2}(-[A-Z]{2})?", locale):
        raise ConfigurationError("pipeline.macos_stt.locale: usa un código como es-MX")
    _choice(options["model"], "pipeline.macos_stt.model", MACOS_STT_MODELS)
    terms = options["vocabulary"]
    if not isinstance(terms, list) or not all(isinstance(t, str) and t.strip() for t in terms):
        raise ConfigurationError("pipeline.macos_stt.vocabulary: usa una lista de textos")
    timeout = options["startup_timeout_seconds"]
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
        raise ConfigurationError(
            "pipeline.macos_stt.startup_timeout_seconds: usa un número positivo finito"
        )
    return options


def macos_tts_options(value: Any) -> dict:
    """Validate the native macOS TTS options without importing AVFoundation."""
    options = dict(_mapping(value, "pipeline.macos_tts"))
    defaults = {"voice": "Paulina", "language": "es", "rate": 0.5, "pitch": 1.0}
    if options.keys() - (defaults.keys() | SEGMENT_DEFAULTS.keys()):
        raise ConfigurationError("pipeline.macos_tts: clave desconocida")
    options = _segment_options(defaults | options, "macos_tts")
    if not isinstance(options["voice"], str) or not options["voice"].strip():
        raise ConfigurationError("pipeline.macos_tts.voice: se requiere texto no vacío")
    language = options["language"]
    if not isinstance(language, str) or not re.fullmatch(r"[a-z]{2}(-[A-Z]{2})?", language):
        raise ConfigurationError("pipeline.macos_tts.language: usa un código como es o es-MX")
    for key, low, high in (("rate", 0.0, 1.0), ("pitch", 0.5, 2.0)):
        number = options[key]
        if type(number) not in (int, float) or not low <= number <= high:
            raise ConfigurationError(
                f"pipeline.macos_tts.{key}: usa un número entre {low} y {high}"
            )
    return options


BRIDGE_PHRASES = {
    "enter": "Puente activo con el agente; di mi nombre para hablar conmigo.",
    "exit": "Vuelvo al modo normal.",
    "empty": "El agente terminó sin mensaje.",
    "more": "Hay más detalle disponible.",
}


def conversation_options(value: Any) -> dict:
    """Validate the active transcript, how much of it a resume restores, and the per-conversation
    context files (docs/conversation-resume.md)."""
    options = {
        "transcript": "storage/conversation.json",
        "resume_limit": 400,
        "context_dir": "storage/conversations",
        "context_max_bytes": 8192,
        "context_keep": 30,
        "context_window": 20,
        "answer_wait_seconds": 10,
        "break_after_hours": 3,
    }
    supplied = dict(_mapping(value, "conversation"))
    if supplied.keys() - options.keys():
        raise ConfigurationError("conversation: clave desconocida")
    options.update(supplied)
    for key in ("transcript", "context_dir"):
        if not isinstance(options[key], str) or not options[key].strip():
            raise ConfigurationError(f"conversation.{key}: se requiere una ruta")
    for key, low in (
        ("resume_limit", 1),
        ("context_max_bytes", 512),
        ("context_keep", 0),
        ("context_window", 1),
    ):
        if type(options[key]) is not int or options[key] < low:
            raise ConfigurationError(f"conversation.{key}: usa un entero mayor o igual a {low}")
    wait = options["answer_wait_seconds"]
    if isinstance(wait, bool) or not isinstance(wait, int | float) or wait < 0:
        raise ConfigurationError("conversation.answer_wait_seconds: usa segundos, 0 o más")
    hours = options["break_after_hours"]
    if isinstance(hours, bool) or not isinstance(hours, int | float) or hours < 0:
        raise ConfigurationError("conversation.break_after_hours: usa horas, 0 o más")
    return options


def dataset_options(value: Any) -> dict:
    """Validate `dataset`: the record of LLM calls kept for training (docs/dataset.md)."""
    options = {"enabled": False, "keep_days": 0, "max_mb": 500}
    supplied = _mapping(value, "dataset")
    if supplied.keys() - options.keys():
        raise ConfigurationError("dataset: clave desconocida")
    options.update(supplied)
    if type(options["enabled"]) is not bool:
        raise ConfigurationError("dataset.enabled: usa true o false")
    for key, low in (("keep_days", 0), ("max_mb", 1)):
        if type(options[key]) is not int or options[key] < low:
            raise ConfigurationError(f"dataset.{key}: usa un entero mayor o igual a {low}")
    return options


def context_window_options(value: Any, model: str | None = None) -> int | None:
    """Validate `context_windows` and return the window (tokens) for `model`, else `default`."""
    windows = _mapping(value, "context_windows")
    for key, size in windows.items():
        if not isinstance(key, str) or type(size) is not int or size <= 0:
            raise ConfigurationError(
                f"context_windows.{key}: usa clave de texto y un entero positivo de tokens"
            )
    return windows.get(model, windows.get("default"))


def mailbox_options(value: Any) -> dict:
    """Per-source defaults of the pending mailbox: `hold` (seconds an entry waits, from its
    first arrival) and `expires` (seconds until it is dropped; null = never). Neutral when
    absent (docs/architecture.md, «Voz proactiva»). `focus_window`: seconds a subject stays in
    focus after the user addressed it through a tool (0 turns that rule off)."""
    supplied = _mapping(value, "mailbox")
    if supplied.keys() - {"sources", "focus_window"}:
        raise ConfigurationError("mailbox: clave desconocida")
    window = supplied.get("focus_window", 120)
    if isinstance(window, bool) or not isinstance(window, int | float) or window < 0:
        raise ConfigurationError("mailbox.focus_window: usa un número de segundos, 0 o más")
    sources = {}
    for name, rule in _mapping(supplied.get("sources", {}), "mailbox.sources").items():
        rule = _mapping(rule, f"mailbox.sources.{name}")
        if rule.keys() - {"hold", "expires", "kinds", "priority"}:
            raise ConfigurationError(f"mailbox.sources.{name}: clave desconocida")
        sources[name] = _mailbox_rule(rule, f"mailbox.sources.{name}")
    return {"sources": sources, "focus_window": float(window)}


def _mailbox_rule(rule: dict, path: str) -> dict:
    """Only the keys supplied: a `kind` rule inherits the rest from its source."""
    out: dict = {}
    for key in ("hold", "expires"):
        value = rule.get(key)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
            raise ConfigurationError(f"{path}.{key}: usa un número de segundos mayor o igual a 0")
        out[key] = float(value)
    if "priority" in rule:  # `digest` waits for the summary; `urgent` asks whether to see it now
        if rule["priority"] not in ("report", "digest", "urgent"):
            raise ConfigurationError(f"{path}.priority: usa report, digest o urgent")
        out["priority"] = rule["priority"]
    if "kinds" in rule:  # same keys, per `kind` of the source
        out["kinds"] = {
            kind: _mailbox_rule(_mapping(r, f"{path}.kinds.{kind}"), f"{path}.kinds.{kind}")
            for kind, r in _mapping(rule["kinds"], f"{path}.kinds").items()
        }
    return out


def reading_options(value: Any) -> dict:
    """Validate the reading tool: file limit, pacing, auto-resume and the optional own voice."""
    options = {
        "max_file_mb": 5,
        "lead_seconds": 1.0,
        "resume_delay_seconds": 1.5,
        "auto_resume": True,
    }
    supplied = dict(_mapping(value, "reading"))
    if supplied.keys() - (options.keys() | {"voice", "voice_path"}):
        raise ConfigurationError("reading: clave desconocida")
    options.update(supplied)
    for key in ("max_file_mb", "lead_seconds", "resume_delay_seconds"):
        number = options[key]
        if type(number) not in (int, float) or not math.isfinite(number) or number <= 0:
            raise ConfigurationError(f"reading.{key}: usa un número positivo")
    if type(options["auto_resume"]) is not bool:
        raise ConfigurationError("reading.auto_resume: se requiere un booleano")
    for key in ("voice", "voice_path"):
        if key in options and (not isinstance(options[key], str) or not options[key].strip()):
            raise ConfigurationError(f"reading.{key}: se requiere texto no vacío")
    if "voice_path" in options and "voice" not in options:
        raise ConfigurationError("reading.voice_path: requiere voice con un nombre")
    return options


def files_options(value: Any) -> dict:
    """Validate local-file settings: allowed roots and limits for images looked at by path."""
    options = {"roots": ["~"], "max_file_mb": 20, "max_image_side": 1568}
    supplied = dict(_mapping(value, "files"))
    if supplied.keys() - options.keys():
        raise ConfigurationError("files: clave desconocida")
    options.update(supplied)
    roots = options["roots"]
    if not isinstance(roots, list) or not roots:
        raise ConfigurationError("files.roots: usa una lista de rutas")
    if any(not isinstance(root, str) or not root.strip() for root in roots):
        raise ConfigurationError("files.roots: cada raíz debe ser texto no vacío")
    mb = options["max_file_mb"]
    if type(mb) not in (int, float) or not math.isfinite(mb) or mb <= 0:
        raise ConfigurationError("files.max_file_mb: usa un número positivo")
    side = options["max_image_side"]
    if type(side) is not int or side <= 0:
        raise ConfigurationError("files.max_image_side: usa un entero positivo")
    return options


def projects_options(value: Any) -> dict:
    """Validate `projects` (add-active-project-context): the folder of the project cards."""
    options = {"dir": "eurus/memory/projects"}
    supplied = _mapping(value, "projects")
    if supplied.keys() - options.keys():
        raise ConfigurationError("projects: clave desconocida")
    options.update(supplied)
    if not isinstance(options["dir"], str) or not options["dir"].strip():
        raise ConfigurationError("projects.dir: usa una ruta no vacía")
    return options


def cognee_options(value: Any) -> dict:
    """Validate `cognee` (docs/cognee.md): what it searches instead of Eurus' own index."""
    options = {"use": []}
    supplied = _mapping(value, "cognee")
    if supplied.keys() - options.keys():
        raise ConfigurationError("cognee: clave desconocida")
    options.update(supplied)
    if not isinstance(options["use"], list):
        raise ConfigurationError("cognee.use: usa una lista")
    for name in options["use"]:
        _choice(name, "cognee.use", COGNEE_DATASETS)
    return options


def notes_options(value: Any) -> dict:
    """Validate `notes` (docs/notes.md): whether to use the Obsidian vault and which; empty: the
    one that has the projects. One that is not there now (another disk) is no error."""
    options = {"enabled": True, "vault": ""}
    supplied = _mapping(value, "notes")
    if supplied.keys() - options.keys():
        raise ConfigurationError("notes: clave desconocida")
    options.update(supplied)
    if not isinstance(options["enabled"], bool):
        raise ConfigurationError("notes.enabled: usa true o false")
    if not isinstance(options["vault"], str):
        raise ConfigurationError("notes.vault: usa una ruta")
    options["vault"] = options["vault"].strip()
    return options


def tasks_options(value: Any) -> dict:
    """Validate `tasks` (seguimiento-de-tareas): how many task sessions work at once (0: no
    limit) and `provider/model` of the judge; empty: the default."""
    options = {"max_active": 3, "judge": ""}
    supplied = dict(_mapping(value, "tasks"))
    supplied.pop("models", None)  # retired: the model is chosen with the user in each task
    if supplied.keys() - options.keys():
        raise ConfigurationError("tasks: clave desconocida")
    options.update(supplied)
    if type(options["max_active"]) is not int or options["max_active"] < 0:
        raise ConfigurationError("tasks.max_active: usa 0 o un entero positivo")
    options["judge"] = options["judge"] or ""
    if not isinstance(options["judge"], str):
        raise ConfigurationError("tasks.judge: usa un texto «proveedor/modelo»")
    return options


def routines_options(value: Any) -> dict:
    options = {"model": "", **_mapping(value, "routines")}
    if options.keys() != {"model"}:
        raise ConfigurationError("routines: clave desconocida")
    model = options["model"] = options["model"] or ""
    if not isinstance(model, str) or (model and not all(model.partition("/"))):
        raise ConfigurationError("routines.model: usa un texto «proveedor/modelo»")
    return options


def reviews_options(value: Any) -> dict:
    from eurus.application.reviews import NO_WEEK, QUESTIONS, WEEKDAYS

    options = {
        "day_at": "",
        "week_day": NO_WEEK,
        "day_questions": QUESTIONS["day"],
        "week_questions": QUESTIONS["week"],
        **_mapping(value, "reviews"),
    }
    if len(options) != 4:
        raise ConfigurationError("reviews: clave desconocida")
    at = options["day_at"] = options["day_at"] or ""
    if not isinstance(at, str) or (at and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", at)):
        raise ConfigurationError("reviews.day_at: usa una hora HH:MM, o déjala vacía")
    _choice(options["week_day"], "reviews.week_day", (NO_WEEK, *WEEKDAYS))
    for key in ("day_questions", "week_questions"):
        asked = options[key]
        if not isinstance(asked, list) or not all(isinstance(q, str) for q in asked):
            raise ConfigurationError(f"reviews.{key}: usa una lista de preguntas")
        options[key] = [" ".join(q.split()) for q in asked if q.strip()]
    return options


def tool_context_options(value: Any) -> dict:
    """`tool_contexts.exclude`: per context, the tools the user handles in the window. A list
    present replaces the default; an empty one re-enables everything (docs/tool-contexts.md)."""
    from eurus.agent.contexts import CONTEXT_NAMES, DEFAULT_EXCLUDE  # stdlib-only module

    supplied = _mapping(value, "tool_contexts")
    if supplied.keys() - {"exclude"}:
        raise ConfigurationError("tool_contexts: clave desconocida")
    exclude = {name: tuple(tools) for name, tools in DEFAULT_EXCLUDE.items()}
    for name, tools in _mapping(supplied.get("exclude", {}), "tool_contexts.exclude").items():
        if name not in CONTEXT_NAMES:
            raise ConfigurationError(f"tool_contexts.exclude: contexto desconocido {name}")
        if not isinstance(tools, list) or any(not isinstance(t, str) or not t for t in tools):
            raise ConfigurationError(f"tool_contexts.exclude.{name}: usa una lista de nombres")
        exclude[name] = tuple(tools)
    return {"exclude": exclude}


def screen_options(value: Any) -> dict:
    """Validate the shared-screen settings; `width` is the inference width of a looked frame."""
    options = {"width": 1280}
    supplied = dict(_mapping(value, "screen"))
    if supplied.keys() - options.keys():
        raise ConfigurationError("screen: clave desconocida")
    options.update(supplied)
    if type(options["width"]) is not int or options["width"] <= 0:
        raise ConfigurationError("screen.width: usa un entero positivo")
    return options


def place_options(value: Any) -> dict:
    """Validate `place` (docs/live-state.md): how much Eurus may know of where the user is
    (`off`: nothing, `app`: app and window, `content`: may also look) and the private apps."""
    options = {"level": "app", "exclude": []}
    supplied = _mapping(value, "place")
    if supplied.keys() - options.keys():
        raise ConfigurationError("place: clave desconocida")
    options.update(supplied)
    if options["level"] not in ("off", "app", "content"):
        raise ConfigurationError("place.level: usa off, app o content")
    exclude = options["exclude"]
    if not isinstance(exclude, list) or any(not isinstance(n, str) for n in exclude):
        raise ConfigurationError("place.exclude: usa una lista de nombres de app")
    options["exclude"] = [n.strip() for n in exclude if n.strip()]
    return options


def bridge_options(value: Any) -> dict:
    """Validate the voice bridge (user ↔ code agent) settings; every key has a default."""
    options = {"name": "Eurus", "aliases": ["euros"], "fuzzy_threshold": 0.8, "spoken_cap": 600}
    supplied = dict(_mapping(value, "bridge"))
    phrases = BRIDGE_PHRASES | _mapping(supplied.pop("phrases", {}), "bridge.phrases")
    phrases.pop("queued", None)  # no longer said; older configurations still carry it
    if supplied.keys() - options.keys():
        raise ConfigurationError("bridge: clave desconocida")
    options.update(supplied)
    if not isinstance(options["name"], str) or not options["name"].strip():
        raise ConfigurationError("bridge.name: se requiere texto no vacío")
    aliases = options["aliases"]
    if not isinstance(aliases, list) or not all(isinstance(a, str) and a.strip() for a in aliases):
        raise ConfigurationError("bridge.aliases: usa una lista de textos no vacíos")
    threshold = options["fuzzy_threshold"]
    if type(threshold) not in (int, float) or not 0 <= threshold <= 1:
        raise ConfigurationError("bridge.fuzzy_threshold: usa un número entre 0 y 1")
    if type(options["spoken_cap"]) is not int or options["spoken_cap"] <= 0:
        raise ConfigurationError("bridge.spoken_cap: usa un entero positivo")
    if phrases.keys() - BRIDGE_PHRASES.keys():
        raise ConfigurationError("bridge.phrases: clave desconocida")
    for key, text in phrases.items():
        if not isinstance(text, str) or not text.strip():
            raise ConfigurationError(f"bridge.phrases.{key}: se requiere texto no vacío")
    options["phrases"] = phrases
    return options


# Patterns (matched at the start of each chained command) the assistant approves unasked;
# the commented copy lives in config.yaml.
TRUSTED_COMMANDS = [
    r"^(uv run )?(python -m )?pytest\b",
    r"^(uv run )?ruff (check|format)\b",
    r"^cargo (test|build|check|clippy)\b",
    r"^pnpm (test|typecheck|build)\b",
    r"^(npx )?tsc\b",
    r"^npm test\b",
    r"^go test\b",
]


def code_agents_options(value: Any) -> dict:
    """Validate the code agent settings (autonomous replies); every key has a default."""
    options = {
        "auto_reply": True,
        "auto_reply_limit": 4,
        "card_model": "",
        "trusted_commands": TRUSTED_COMMANDS,
    }
    supplied = _mapping(value, "code_agents")
    if supplied.keys() - options.keys():
        raise ConfigurationError("code_agents: clave desconocida")
    options.update(supplied)
    if type(options["auto_reply"]) is not bool:
        raise ConfigurationError("code_agents.auto_reply: usa true o false")
    if type(options["auto_reply_limit"]) is not int or options["auto_reply_limit"] < 1:
        raise ConfigurationError("code_agents.auto_reply_limit: usa un entero positivo")
    options["card_model"] = options["card_model"] or ""
    if not isinstance(options["card_model"], str):
        raise ConfigurationError("code_agents.card_model: usa un texto «proveedor/modelo»")
    patterns = options["trusted_commands"]
    if not isinstance(patterns, list) or not all(isinstance(p, str) for p in patterns):
        raise ConfigurationError("code_agents.trusted_commands: usa una lista de expresiones")
    for pattern in patterns:
        try:
            re.compile(pattern)
        except re.error:
            raise ConfigurationError(
                "code_agents.trusted_commands: expresión regular inválida"
            ) from None
    return options


def skills_options(value: Any) -> dict:
    """Validate `skills`: the code agent that writes skill scripts (`skill_build`)."""
    supplied = _mapping(value, "skills")
    if supplied.keys() - {"builder"}:
        raise ConfigurationError("skills: clave desconocida")
    builder = {"profile": "claude", "model": None}
    given = _mapping(supplied.get("builder", {}), "skills.builder")
    if given.keys() - builder.keys():
        raise ConfigurationError("skills.builder: clave desconocida")
    builder.update(given)
    if not isinstance(builder["profile"], str) or not builder["profile"].strip():
        raise ConfigurationError("skills.builder.profile: se requiere texto no vacío")
    if builder["model"] is not None and not isinstance(builder["model"], str):
        raise ConfigurationError("skills.builder.model: usa texto o null")
    return {"builder": builder}


TOOL_SCRIPTS_EXCLUDE = [
    "script_run", "skill_run", "skill_manage", "new_conversation", "sleep", "stay_silent",
    "compact_conversation", "tool_context", "permission_choose", "permission_describe", "recall",
    "settings",
]  # fmt: skip
TOOL_SCRIPTS_RESERVED = ["*send*", "*mail*", "*pay*", "*publish*"]


def tool_scripts_options(value: Any) -> dict:
    """Validate `tool_scripts` (add-tool-scripts): the code mode and its safety knobs."""
    options = {
        "enabled": False,
        "keep_days": 14,
        "judge": None,
        "exclude": TOOL_SCRIPTS_EXCLUDE,
        "reserved_tools": TOOL_SCRIPTS_RESERVED,
    }
    supplied = _mapping(value, "tool_scripts")
    if supplied.keys() - options.keys():
        raise ConfigurationError("tool_scripts: clave desconocida")
    options.update(supplied)
    if type(options["enabled"]) is not bool:
        raise ConfigurationError("tool_scripts.enabled: usa true o false")
    if type(options["keep_days"]) is not int or options["keep_days"] < 1:
        raise ConfigurationError("tool_scripts.keep_days: usa un entero positivo")
    for key in ("exclude", "reserved_tools"):
        names = options[key]
        if not isinstance(names, list) or any(not isinstance(n, str) or not n for n in names):
            raise ConfigurationError(f"tool_scripts.{key}: usa una lista de nombres")
    judge = options["judge"]
    if judge is not None:
        judge = _mapping(judge, "tool_scripts.judge")
        if judge.keys() - {"provider", "model"}:
            raise ConfigurationError("tool_scripts.judge: clave desconocida")
        _choice(judge.get("provider"), "tool_scripts.judge.provider", JUDGE_PROVIDERS)
        model = judge.get("model")
        if model is not None and (not isinstance(model, str) or not model.strip()):
            raise ConfigurationError("tool_scripts.judge.model: se requiere un nombre de modelo")
        options["judge"] = {"provider": judge["provider"], "model": model}
    return options


def wake_word_options(value: Any) -> dict:
    """Validate the wake word ("Eurus") detector and its sleep timers; every key has a default."""
    options = {
        "enabled": True,
        "model_path": "storage/models/wakeword/eurus.onnx",
        "threshold": 0.5,
        "sleep_after_seconds": 120,
        "reply_window_seconds": 15,
    }
    supplied = _mapping(value, "pipeline.wake_word")
    if supplied.keys() - options.keys():
        raise ConfigurationError("pipeline.wake_word: clave desconocida")
    options.update(supplied)
    if type(options["enabled"]) is not bool:
        raise ConfigurationError("pipeline.wake_word.enabled: usa true o false")
    if not isinstance(options["model_path"], str) or not options["model_path"].strip():
        raise ConfigurationError("pipeline.wake_word.model_path: se requiere una ruta")
    threshold = options["threshold"]
    if type(threshold) not in (int, float) or not 0 <= threshold <= 1:
        raise ConfigurationError("pipeline.wake_word.threshold: usa un número entre 0 y 1")
    for key in ("sleep_after_seconds", "reply_window_seconds"):
        seconds = options[key]
        if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds <= 0:
            raise ConfigurationError(f"pipeline.wake_word.{key}: usa un número positivo")
    return options


class _UniqueLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        mapping = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            try:
                if key in mapping:
                    raise ConfigurationError("config: clave YAML duplicada")
                mapping[key] = self.construct_object(value_node, deep=deep)
            except TypeError:
                raise ConfigurationError("config: clave YAML inválida") from None
        return mapping


# Direct by default only the tools the user's words do not ask for, so a search on them would
# miss: saving to memory unasked and looking back in it, reading an offloaded result
# (`recall ref`), the "yes" to the offer of the last conversation, going quiet, the review when
# they say goodbye for the day, and code mode's chains. Everything else is found.
TOOL_SEARCH_CORE = [
    "memory", "memory_search", "recall", "resume_last_conversation", "sleep", "stay_silent",
    "goals_review", "script_run",
]  # fmt: skip
# evals/tool_search/sweep.py with embeddings, chosen on half the queries.
TOOL_SEARCH_RANKING = {
    "seeds": 2,
    "spread": 0.25,
    "boost": 1.0,
    "penalty": 0.75,
    "lexical_weight": 0.5,
}
EMBEDDING_KINDS = ("onnx", "bert")
COGNEE_DATASETS = ("memory", "notes")
# Downloaded from Hugging Face on first use when its folder is missing (docs/tool-search.md).
TOOL_SEARCH_EMBEDDINGS = {
    "kind": "onnx",
    "path": "storage/models/e5-small",
    "pooling": "mean",
    "repo": "Xenova/multilingual-e5-small",
}


def tool_search_options(value: Any) -> dict:
    """Validate `tool_search` (docs/tool-search.md): core tools, top k, ranking and model."""
    options = {
        "enabled": False,
        "top_k": 8,
        "core": TOOL_SEARCH_CORE,
        "locked": ["admin"],
        "skills": True,
        "learn_examples": True,
        "ranking": dict(TOOL_SEARCH_RANKING),
        "embeddings": TOOL_SEARCH_EMBEDDINGS,
    }
    supplied = _mapping(value, "tool_search")
    if supplied.keys() - options.keys():
        raise ConfigurationError("tool_search: clave desconocida")
    options.update({k: v for k, v in supplied.items() if k != "ranking"})
    for key in ("enabled", "skills", "learn_examples"):
        if type(options[key]) is not bool:
            raise ConfigurationError(f"tool_search.{key}: usa true o false")
    if type(options["top_k"]) is not int or not 1 <= options["top_k"] <= 30:
        raise ConfigurationError("tool_search.top_k: usa un entero de 1 a 30")
    for key in ("core", "locked"):
        names = options[key]
        if not isinstance(names, list) or any(not isinstance(n, str) or not n for n in names):
            raise ConfigurationError(f"tool_search.{key}: usa una lista de nombres")
    ranking = _mapping(supplied.get("ranking", {}), "tool_search.ranking")
    if ranking.keys() - TOOL_SEARCH_RANKING.keys():
        raise ConfigurationError("tool_search.ranking: clave desconocida")
    for key, number in ranking.items():
        if isinstance(number, bool) or not isinstance(number, int | float) or number < 0:
            raise ConfigurationError(f"tool_search.ranking.{key}: usa un número no negativo")
        options["ranking"][key] = number
    options["ranking"]["seeds"] = int(options["ranking"]["seeds"])
    embeddings = _mapping(options["embeddings"], "tool_search.embeddings")
    if embeddings.keys() - {"kind", "path", "file", "pooling", "repo"}:
        raise ConfigurationError("tool_search.embeddings: clave desconocida")
    _choice(embeddings.get("kind", "onnx"), "tool_search.embeddings.kind", EMBEDDING_KINDS)
    for key in ("path", "repo"):
        if key in embeddings and (
            not isinstance(embeddings[key], str) or not embeddings[key].strip()
        ):
            raise ConfigurationError(f"tool_search.embeddings.{key}: usa un texto")
    if "path" not in embeddings:
        raise ConfigurationError("tool_search.embeddings.path: se requiere una carpeta")
    _choice(embeddings.get("pooling", "cls"), "tool_search.embeddings.pooling", ("cls", "mean"))
    embeddings = {"kind": "onnx", "pooling": "cls", "file": None, "repo": None, **embeddings}
    options["embeddings"] = embeddings
    # Names the vector cache: a different model or file never reuses another's vectors.
    options["embeddings_id"] = re.sub(
        r"[^A-Za-z0-9]+",
        "-",
        f"{embeddings['kind']}-{embeddings['path']}-{embeddings['file'] or ''}",
    ).strip("-")[-80:]
    return options


GUEST_PROVIDERS = (*LLM_PROVIDERS, "realtime")


def guests_options(value: Any) -> dict:
    """Validate `guests`: agents Eurus can hand the conversation to (docs/guests.md)."""
    guests = {}
    for name, spec in _mapping(value, "guests").items():
        key = f"guests.{name}"
        if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_-]*", name):
            raise ConfigurationError(f"{key}: usa minúsculas, cifras, guion o guion bajo")
        options = {"description": "", "instructions": "", "llm": {}, "share_turns": 6}
        supplied = _mapping(spec, key)
        if supplied.keys() - options.keys():
            raise ConfigurationError(f"{key}: clave desconocida")
        options.update(supplied)
        for field in ("description", "instructions"):
            if not isinstance(options[field], str) or not options[field].strip():
                raise ConfigurationError(f"{key}.{field}: se requiere un texto")
        model = dict(_mapping(options["llm"], f"{key}.llm"))
        if model.keys() - {"provider", "model", "voice"}:
            raise ConfigurationError(f"{key}.llm: clave desconocida")
        _choice(model.get("provider"), f"{key}.llm.provider", GUEST_PROVIDERS)
        for field in ("model", "voice"):
            if field in model and (not isinstance(model[field], str) or not model[field].strip()):
                raise ConfigurationError(f"{key}.llm.{field}: se requiere un texto")
        if type(options["share_turns"]) is not int or options["share_turns"] < 0:
            raise ConfigurationError(f"{key}.share_turns: usa un entero, 0 o más")
        guests[name] = {**options, "llm": model}
    return guests


def _mapping(value: Any, key: str) -> dict:
    if not isinstance(value, dict):
        raise ConfigurationError(f"{key}: se requiere un objeto YAML")
    return value


def _choice(value: Any, key: str, choices: tuple[str, ...]) -> str:
    if value not in choices:
        raise ConfigurationError(f"{key}: usa {', '.join(choices)}")
    return value


@dataclass(frozen=True)
class Settings:
    data: dict
    engine: str
    mcp_servers: tuple[ServerConfig, ...] = ()

    @property
    def code_agents(self) -> dict:
        return code_agents_options(self.data.get("code_agents", {}))

    @property
    def mailbox(self) -> dict:
        return mailbox_options(self.data.get("mailbox", {}))

    @property
    def tool_scripts(self) -> dict:
        return tool_scripts_options(self.data.get("tool_scripts", {}))

    @property
    def dataset(self) -> dict:
        return dataset_options(self.data.get("dataset", {}))

    @property
    def tool_search(self) -> dict:
        return tool_search_options(self.data.get("tool_search", {}))

    @property
    def tasks(self) -> dict:
        return tasks_options(self.data.get("tasks", {}))

    @property
    def routines(self) -> dict:
        return routines_options(self.data.get("routines", {}))

    @property
    def reviews(self) -> dict:
        return reviews_options(self.data.get("reviews", {}))

    @property
    def projects_dir(self) -> Path:
        from eurus.config.paths import project_path

        return project_path(projects_options(self.data.get("projects", {}))["dir"])

    @property
    def notes(self) -> dict:
        return notes_options(self.data.get("notes", {}))

    @property
    def cognee(self) -> dict:
        return cognee_options(self.data.get("cognee", {}))

    @property
    def skill_builder(self) -> dict:
        return skills_options(self.data.get("skills", {}))["builder"]

    @property
    def wake_word(self) -> dict:
        return wake_word_options(self.data.get("pipeline", {}).get("wake_word", {}))

    @property
    def context_window(self) -> int | None:
        """Window of the model in use; `llm.model` names the realtime one (optional)."""
        model = (
            self.data.get("pipeline", {}).get("llm_model")
            if self.engine == "pipeline"
            else self.data.get("llm", {}).get("model")
        )
        return context_window_options(self.data.get("context_windows", {}), model)

    @property
    def log_path(self) -> Path:
        return package_path(self.data.get("logging", {}).get("file", "storage/logs/eurus.log"))

    def validate_credentials(self, *, interaction: str = "voice") -> None:
        _choice(interaction, "interaction", ("voice", "text"))
        pipeline = self.data.get("pipeline", {})
        needs_openai = (
            self.engine == "realtime" or pipeline.get("llm_provider", "openai") == "openai"
        )
        if interaction == "voice" and self.engine == "pipeline":
            provider = _choice(
                pipeline.get("tts_provider", "phonon"), "pipeline.tts_provider", TTS_PROVIDERS
            )
            if provider == "elevenlabs" and not os.getenv("EURUS_ELEVENLABS_API_KEY"):
                raise ConfigurationError(
                    "EURUS_ELEVENLABS_API_KEY: configura la credencial para voz"
                )
        if needs_openai and not os.getenv("EURUS_OPENAI_API_KEY"):
            raise ConfigurationError("EURUS_OPENAI_API_KEY: configura la credencial del proveedor")
        if pipeline.get("llm_provider") == "openrouter" and not os.getenv(
            "EURUS_OPENROUTER_API_KEY"
        ):
            raise ConfigurationError(
                "EURUS_OPENROUTER_API_KEY: configura la credencial del proveedor"
            )
        if pipeline.get("llm_provider") == "anthropic" and not os.getenv("EURUS_ANTHROPIC_API_KEY"):
            raise ConfigurationError(
                "EURUS_ANTHROPIC_API_KEY: configura la credencial del proveedor"
            )


def settings_from_dict(
    data: dict, *, engine: str | None = None, resolve_mcp_env: bool = True
) -> Settings:
    data = deepcopy(_mapping(data, "config"))
    for section in ("voice", "pipeline", "llm", "logging"):
        if section in data:
            _mapping(data[section], section)
    selected = _choice(
        engine if engine is not None else data.get("voice", {}).get("mode", "realtime"),
        "voice.mode",
        VOICE_MODES,
    )
    pipeline = data.get("pipeline", {})
    _choice(pipeline.get("stt_provider", "mlx_whisper"), "pipeline.stt_provider", STT_PROVIDERS)
    if "mlx_whisper" in pipeline:
        mlx_whisper_options(pipeline["mlx_whisper"])
    if selected == "pipeline":
        _choice(pipeline.get("tts_provider", "phonon"), "pipeline.tts_provider", TTS_PROVIDERS)
        _choice(pipeline.get("llm_provider", "openai"), "pipeline.llm_provider", LLM_PROVIDERS)
        if "llm_model" in pipeline and (
            not isinstance(pipeline["llm_model"], str) or not pipeline["llm_model"].strip()
        ):
            raise ConfigurationError("pipeline.llm_model: se requiere un nombre de modelo")
        if pipeline.get("llm_effort") is not None:
            _choice(pipeline["llm_effort"], "pipeline.llm_effort", EFFORTS)
        limit = pipeline.get("llm_max_tokens")
        if limit is not None and (type(limit) is not int or limit < 1024):
            raise ConfigurationError("pipeline.llm_max_tokens: usa un entero desde 1024")
    logging = data.get("logging", {})
    if "file" in logging and not isinstance(logging["file"], str):
        raise ConfigurationError("logging.file: se requiere una ruta")
    for key in ("elevenlabs", "vad", "interruption"):
        if key in pipeline:
            _mapping(pipeline[key], f"pipeline.{key}")
    if "endpointing" in pipeline:
        endpointing_options(pipeline["endpointing"])
    if "acp" in pipeline:
        acp_llm_options(pipeline["acp"])
    _choice(
        pipeline.get("turn_detection", "model"), "pipeline.turn_detection", TURN_DETECTION_MODES
    )
    threshold = pipeline.get("turn_threshold", 0.6)
    if type(threshold) not in (int, float) or not 0 <= threshold <= 1:
        raise ConfigurationError("pipeline.turn_threshold: usa un número entre 0 y 1")
    if "macos_stt" in pipeline:
        macos_stt_options(pipeline["macos_stt"])
    if "macos_tts" in pipeline:
        macos_tts_options(pipeline["macos_tts"])
    if "phonon" in pipeline:
        phonon_options(pipeline["phonon"])
    if "wake_word" in pipeline:
        wake_word_options(pipeline["wake_word"])
    if "bridge" in data:
        bridge_options(data["bridge"])
    if "code_agents" in data:
        code_agents_options(data["code_agents"])
    if "skills" in data:
        skills_options(data["skills"])
    if "tool_scripts" in data:
        tool_scripts_options(data["tool_scripts"])
    if "tool_search" in data:
        tool_search_options(data["tool_search"])
    if "screen" in data:
        screen_options(data["screen"])
    if "place" in data:
        place_options(data["place"])
    if "files" in data:
        files_options(data["files"])
    if "projects" in data:
        projects_options(data["projects"])
    if "notes" in data:
        notes_options(data["notes"])
    if "cognee" in data:
        cognee_options(data["cognee"])
    if "tasks" in data:
        tasks_options(data["tasks"])
    if "routines" in data:
        routines_options(data["routines"])
    if "reviews" in data:
        reviews_options(data["reviews"])
    if "reading" in data:
        reading_options(data["reading"])
    if "conversation" in data:
        conversation_options(data["conversation"])
    if "dataset" in data:
        dataset_options(data["dataset"])
    if "guests" in data:
        guests_options(data["guests"])
    if "mailbox" in data:
        mailbox_options(data["mailbox"])
    if "tool_contexts" in data:
        tool_context_options(data["tool_contexts"])
    context_window_options(data.get("context_windows", {}))
    try:
        servers = parse_servers(data.get("mcp", {}), resolve_env=resolve_mcp_env)
    except ValueError as exc:
        raise ConfigurationError(str(exc)) from None
    return Settings(data, selected, servers)


def _apply_voice_switches(data: Any, path: Path | None) -> Any:
    """`storage/settings.json` over config.yaml, registered switches only (voice-settings).
    A value that no longer validates names the file as its origin; an unknown key is ignored."""
    import json
    import logging

    from eurus.application import settings_registry as registry
    from eurus.config.overrides import merge, set_override

    hint = "borra storage/settings.json para volver a config.yaml"
    try:
        saved = registry.read(path)
    except (OSError, ValueError):
        raise ConfigurationError(f"settings.json: JSON inválido; {hint}") from None
    if not saved or not isinstance(data, dict):
        return data
    overlay: dict = {}
    for key, value in saved.items():
        switch = registry.SWITCHES.get(key)
        if switch is None:
            logging.getLogger(__name__).warning("settings.json: clave ignorada | %s", key)
            continue
        try:
            value = registry.coerce(switch, value)
        except ValueError:
            raise ConfigurationError(
                f"{key}: valor inválido {json.dumps(value)} (guardado por voz; {hint})"
            ) from None
        overlay = set_override(overlay, key, value)
    return merge(data, overlay)


def child_env() -> dict[str, str]:
    """Entorno para procesos que Eurus lanza (hosts ACP y de terminales).

    Las credenciales de `.env` son solo de Eurus: si llegan a Claude Code o a una shell, facturan
    contra ellas en vez del login propio de esa herramienta.
    """
    from dotenv import dotenv_values

    secrets = dotenv_values(PROJECT_DIR / ".env").keys()
    return {k: v for k, v in os.environ.items() if k not in secrets}


def load_settings(
    path: str | Path = CONFIG_PATH,
    *,
    engine: str | None = None,
    environment: bool = False,
    resolve_mcp_env: bool = True,
    overrides_path: Path | None = None,
    settings_path: Path | None = None,
) -> Settings:
    if environment:
        from dotenv import load_dotenv

        load_dotenv(PROJECT_DIR / ".env")
    try:
        data = yaml.load(project_path(path).read_text(encoding="utf-8"), Loader=_UniqueLoader)
    except (OSError, yaml.YAMLError):
        # Parser exceptions can include the source line, including credentials.
        raise ConfigurationError("config: no se pudo leer un archivo YAML válido") from None
    from eurus.config.overrides import HINT, load_overrides, merge

    data = _apply_voice_switches(data, settings_path)
    overrides = load_overrides(overrides_path)
    if not overrides:
        return settings_from_dict(data, engine=engine, resolve_mcp_env=resolve_mcp_env)
    try:
        merged = merge(_mapping(data, "config"), overrides)
        return settings_from_dict(merged, engine=engine, resolve_mcp_env=resolve_mcp_env)
    except ConfigurationError as exc:
        # A client override may stop validating after an upgrade or a config.yaml edit.
        raise ConfigurationError(f"{exc} (cambio guardado desde el cliente; {HINT})") from None
