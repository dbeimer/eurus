"""`getAgentConfig` / `setAgentConfig` behind the RPC (design D3, D4): schema, values with
their origin, credential status, all-or-nothing validation and the live appliers."""

import math
import os
from collections.abc import Callable
from typing import Any

import yaml

from eurus.application.vault import is_vault
from eurus.config import schema
from eurus.config.overrides import load_overrides, lookup, merge, set_override, write_overrides
from eurus.config.paths import CONFIG_PATH, project_path
from eurus.config.settings import (
    ConfigurationError,
    _UniqueLoader,
    acp_llm_options,
    bridge_options,
    code_agents_options,
    conversation_options,
    dataset_options,
    endpointing_options,
    files_options,
    macos_stt_options,
    macos_tts_options,
    mlx_whisper_options,
    notes_options,
    phonon_options,
    place_options,
    reading_options,
    reviews_options,
    routines_options,
    screen_options,
    settings_from_dict,
    tasks_options,
    tool_search_options,
)

# Section → its normaliser: fills defaults for `origin: default` and feeds the live appliers
# with the same validated shape the components were built with.
NORMALIZERS: dict[str, Callable[[Any], dict]] = {
    "bridge": bridge_options,
    "code_agents": code_agents_options,
    "conversation": conversation_options,
    "dataset": dataset_options,
    "files": files_options,
    "notes": notes_options,
    "place": place_options,
    "reading": reading_options,
    "reviews": reviews_options,
    "routines": routines_options,
    "screen": screen_options,
    "tasks": tasks_options,
    "tool_search": tool_search_options,
    "pipeline": dict,  # the engines (`stt_provider`, `tts_provider`): the whole section
    "pipeline.acp": acp_llm_options,
    "pipeline.endpointing": endpointing_options,
    "pipeline.phonon": phonon_options,
    "pipeline.macos_stt": macos_stt_options,
    "pipeline.macos_tts": macos_tts_options,
    "pipeline.mlx_whisper": mlx_whisper_options,
}

CREDENTIALS = (
    "EURUS_OPENAI_API_KEY",
    "EURUS_OPENROUTER_API_KEY",
    "EURUS_ANTHROPIC_API_KEY",
    "EURUS_ELEVENLABS_API_KEY",
    "LIVEKIT_URL",
    "LIVEKIT_API_KEY",
    "LIVEKIT_API_SECRET",
)


def credential_status(data: dict) -> list[dict]:
    """Name, whether set and whether the active configuration needs it. Never the value."""
    pipeline = data.get("pipeline", {})
    realtime = data.get("voice", {}).get("mode", "realtime") == "realtime"
    required = {
        "EURUS_OPENAI_API_KEY": realtime
        or pipeline.get("llm_provider", "openai") == "openai"
        or pipeline.get("tts_provider", "openai") == "openai",
        "EURUS_OPENROUTER_API_KEY": pipeline.get("llm_provider") == "openrouter",
        "EURUS_ANTHROPIC_API_KEY": pipeline.get("llm_provider") == "anthropic",
        "EURUS_ELEVENLABS_API_KEY": "elevenlabs"
        in (pipeline.get("tts_provider"), pipeline.get("stt_provider")),
    }
    return [
        {"name": name, "set": bool(os.getenv(name)), "required": required.get(name, True)}
        for name in CREDENTIALS
    ]


# Phonon voices are embedding files in one folder: a voice setting offers their names and
# picking one points its (read-only) path at the file, so the room never names a path.
VOICE_DIR = "storage/models/phonon-voices"
VOICES = {
    "pipeline.phonon.voice": "pipeline.phonon.voice_path",
    "reading.voice": "reading.voice_path",
}


def phonon_voices() -> list[str]:
    folder = project_path(VOICE_DIR)
    return sorted(p.stem for p in folder.glob("*.safetensors")) if folder.is_dir() else []


def _published(f: schema.Field, value: Any, voices: list[str]) -> dict:
    data = f.to_json()
    if f.path in VOICES and voices:
        data["type"] = "choice"
        data["choices"] = voices + (
            [value] if isinstance(value, str) and value not in voices else []
        )
    return data


def _section_of(path: str) -> str | None:
    """Longest normaliser prefix that contains `path`."""
    parts = path.split(".")
    for n in range(len(parts) - 1, 0, -1):
        prefix = ".".join(parts[:n])
        if prefix in NORMALIZERS:
            return prefix
    return None


def _check_type(field: schema.Field, value: Any) -> str | None:
    """The schema's own type and limit checks; `settings_from_dict` does the rest."""
    kind = field.type
    if kind == "boolean":
        return None if isinstance(value, bool) else "usa true o false"
    if kind == "choice":
        return None if value in field.choices else f"usa {', '.join(map(str, field.choices))}"
    if kind in ("number", "integer"):
        ok = (type(value) is int) if kind == "integer" else (type(value) in (int, float))
        if not ok or not math.isfinite(value):
            return "usa un entero" if kind == "integer" else "usa un número"
        if field.min is not None and value < field.min:
            return f"usa un valor mayor o igual a {field.min}"
        if field.max is not None and value > field.max:
            return f"usa un valor menor o igual a {field.max}"
        return None
    if kind in ("list", "lines"):
        ok = isinstance(value, list) and all(isinstance(v, str) for v in value)
        return None if ok else "usa una lista de textos"
    return None if isinstance(value, str) else "usa un texto"


class AgentConfig:
    """One per session: holds the live appliers and the restart-pending list (design D4)."""

    def __init__(self, config_path=CONFIG_PATH, overrides_path=None):
        self.config_path = config_path
        self.overrides_path = overrides_path
        self.appliers: dict[str, Callable[[dict], Any]] = {}  # section prefix → applier
        self.pending: list[str] = []

    def _file(self) -> dict:
        try:
            text = project_path(self.config_path).read_text(encoding="utf-8")
            data = yaml.load(text, Loader=_UniqueLoader)
        except (OSError, yaml.YAMLError):
            raise ConfigurationError("config: no se pudo leer un archivo YAML válido") from None
        return data if isinstance(data, dict) else {}

    def get(self, offset: int = 0) -> dict:
        """One page of at most `PAGE` fields with their values and origin; `next` is the
        offset of the following page (LiveKit caps an RPC payload at 15 KiB)."""
        file_data = self._file()
        overrides = load_overrides(self.overrides_path)
        merged = merge(file_data, overrides)
        normalized: dict[str, dict] = {}
        for section, normalize in NORMALIZERS.items():
            try:
                normalized[section] = normalize(lookup(merged, section, {}))
            except ConfigurationError:
                normalized[section] = {}
        fields = list(schema.FIELDS) + schema.readonly_fields(merged)
        offset = max(0, int(offset or 0))
        page, rest = fields[offset : offset + PAGE], fields[offset + PAGE :]
        values: dict[str, Any] = {}
        origin: dict[str, str] = {}
        for f in page:
            if lookup(overrides, f.path, _MISSING) is not _MISSING:
                values[f.path], origin[f.path] = lookup(merged, f.path), "client"
            elif lookup(file_data, f.path, _MISSING) is not _MISSING:
                values[f.path], origin[f.path] = lookup(file_data, f.path), "file"
            else:
                section = _section_of(f.path)
                key = f.path[len(section) + 1 :] if section else None
                default = lookup(normalized.get(section, {}), key) if section else None
                if default is None:
                    continue  # nothing to show: the component's default is not configurable
                values[f.path], origin[f.path] = default, "default"
        voices = phonon_voices()
        return {
            "schema": [_published(f, values.get(f.path), voices) for f in page],
            "values": values,
            "origin": origin,
            "credentials": credential_status(merged),
            "pendingRestart": list(self.pending),
            "next": offset + PAGE if rest else None,
        }

    def set(self, changes: Any) -> dict:
        if not isinstance(changes, dict) or not changes:
            return {"ok": False, "error": "invalid", "setting": "", "message": "sin cambios"}
        for path, value in changes.items():
            f = schema.BY_PATH.get(path)
            if f is None or schema.readonly_section(path):
                code = "read_only" if schema.readonly_section(path) else "unknown_setting"
                return {"ok": False, "error": code, "setting": path}
            if f.readonly:
                return {"ok": False, "error": "read_only", "setting": path}
            if value is not None and (message := _check_type(f, value)):
                return {"ok": False, "error": "invalid", "setting": path, "message": message}
        folder = (changes.get("notes.vault") or "").strip()
        if folder and not is_vault(project_path(folder)):
            message = "esa carpeta no es una bóveda de Obsidian: elige la que Obsidian abre"
            return {
                "ok": False,
                "error": "invalid",
                "setting": "notes.vault",
                "message": message,
            }
        changes = dict(changes)
        voices = phonon_voices()
        for path in [p for p in changes if p in VOICES]:
            name = changes[path]
            if name is not None and name not in voices:
                message = f"usa una voz de {VOICE_DIR}: {', '.join(voices) or 'no hay ninguna'}"
                return {"ok": False, "error": "invalid", "setting": path, "message": message}
            changes[VOICES[path]] = None if name is None else f"{VOICE_DIR}/{name}.safetensors"
        file_data = self._file()
        overrides = load_overrides(self.overrides_path)
        for path, value in changes.items():
            overrides = set_override(overrides, path, value)
        merged = merge(file_data, overrides)
        try:
            settings_from_dict(merged, resolve_mcp_env=False)
        except ConfigurationError as exc:
            message = str(exc)
            setting = message.split(":", 1)[0].strip()
            if setting not in changes:  # a sibling broke: blame the first changed path
                setting = next(iter(changes))
            return {"ok": False, "error": "invalid", "setting": setting, "message": message}
        write_overrides(overrides, self.overrides_path)
        applied, sections = [], {}
        for path in changes:
            f = schema.BY_PATH[path]
            section = _section_of(path)
            if f.apply == "live" and section in self.appliers:
                sections.setdefault(section, []).append(path)
            elif path not in self.pending:
                self.pending.append(path)
        for section, paths in sections.items():
            self.appliers[section](NORMALIZERS[section](lookup(merged, section, {})))
            applied.extend(paths)
        return {"ok": True, "applied": applied, "pendingRestart": list(self.pending)}


_MISSING = object()
PAGE = 40
