import subprocess
import sys
from pathlib import Path

import pytest

from eurus.config.paths import (
    CONFIG_PATH,
    MEMORY_DIR,
    PACKAGE_DIR,
    PROJECT_DIR,
    project_path,
)
from eurus.config.settings import ConfigurationError, load_settings, settings_from_dict


@pytest.mark.parametrize(
    "options",
    [
        [],
        {"language": "SECRET"},
        {"language": []},
        {"voice": None},
        {"voice": " "},
        {"model_path": 1},
        {"model_path": ""},
        {"voice_path": ""},
        {"voice_path": "storage/SECRET.safetensors"},
        {"model": "SECRET"},
        {"model": "spanish", "language": "en"},
        {"segment_chars": 15},
        {"segment_chars": "SECRET"},
        {"segment_timeout_ms": 0},
        {"segment_timeout_ms": 1001},
        {"SECRET": "token"},
    ],
)
def test_phonon_options_reject_invalid_configuration_without_disclosure(options):
    with pytest.raises(ConfigurationError) as error:
        settings_from_dict({"pipeline": {"phonon": options}})
    assert "SECRET" not in str(error.value)
    assert "token" not in str(error.value)


@pytest.mark.parametrize("language", ["en", "fr", "de", "es", "pt"])
def test_phonon_languages_defaults_and_credentials(monkeypatch, language):
    from eurus.config.settings import phonon_options

    segments = {"segment_chars": 120, "segment_timeout_ms": 150}
    assert phonon_options({}) == {"language": "es", **segments}
    assert phonon_options({"model": "spanish"}) == {
        "model": "spanish",
        "language": "es",
        **segments,
    }
    assert phonon_options({"language": language}) == {"language": language, **segments}
    assert phonon_options({"voice": "default", "model_path": "storage/models/phonon"}) == {
        "language": "es",
        "voice": "default",
        "model_path": "storage/models/phonon",
        **segments,
    }
    assert phonon_options({"segment_chars": 80, "segment_timeout_ms": 100})["segment_chars"] == 80
    monkeypatch.delenv("EURUS_OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("EURUS_ELEVENLABS_API_KEY", raising=False)
    data = {
        "voice": {"mode": "pipeline"},
        "pipeline": {"tts_provider": "phonon", "llm_provider": "ollama", "llm_model": "test"},
    }
    settings_from_dict(data).validate_credentials()
    data["pipeline"]["llm_provider"] = "openai"
    with pytest.raises(ConfigurationError, match="EURUS_OPENAI_API_KEY"):
        settings_from_dict(data).validate_credentials()
    data["pipeline"]["llm_provider"] = "openrouter"
    monkeypatch.delenv("EURUS_OPENROUTER_API_KEY", raising=False)  # a real one may come from .env
    with pytest.raises(ConfigurationError, match="EURUS_OPENROUTER_API_KEY"):
        settings_from_dict(data).validate_credentials()
    monkeypatch.setenv("EURUS_OPENROUTER_API_KEY", "x")
    settings_from_dict(data).validate_credentials()
    monkeypatch.delenv("EURUS_ANTHROPIC_API_KEY", raising=False)
    data["pipeline"]["llm_provider"] = "anthropic"
    with pytest.raises(ConfigurationError, match="EURUS_ANTHROPIC_API_KEY"):
        settings_from_dict(data).validate_credentials()
    monkeypatch.setenv("EURUS_ANTHROPIC_API_KEY", "x")
    settings_from_dict(data).validate_credentials()


def test_phonon_adapter_import_does_not_load_optional_runtime():
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; sys.modules.update(ptts=None, torch=None, mlx=None); "
            "from eurus.adapters.audio.phonon import PhononTTS; "
            "assert PhononTTS().capabilities.streaming",
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_defaults_and_legacy_locations(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert settings_from_dict({}).engine == "realtime"
    assert CONFIG_PATH == PACKAGE_DIR / "config/config.yaml"
    assert MEMORY_DIR == PACKAGE_DIR / "memory"
    assert project_path("storage/models") == PROJECT_DIR / "storage/models"
    assert settings_from_dict({}).log_path == PACKAGE_DIR / "storage/logs/eurus.log"


@pytest.mark.parametrize(
    "source", ["pipeline: [", "- secret", "voice: token", "voice:\n  mode: SECRET"]
)
def test_invalid_configuration_does_not_disclose_source(source, tmp_path):
    path = tmp_path / "settings.yaml"
    path.write_text(source)
    with pytest.raises(ConfigurationError) as error:
        load_settings(path)
    assert "SECRET" not in str(error.value)
    assert "token" not in str(error.value)


def test_voice_validation_deferred_until_requested(monkeypatch):
    monkeypatch.setenv("EURUS_OPENAI_API_KEY", "test")
    monkeypatch.delenv("EURUS_ELEVENLABS_API_KEY", raising=False)
    settings = settings_from_dict(
        {"voice": {"mode": "pipeline"}, "pipeline": {"tts_provider": "elevenlabs"}}
    )
    settings.validate_credentials(interaction="text")
    with pytest.raises(ConfigurationError, match="EURUS_ELEVENLABS_API_KEY"):
        settings.validate_credentials(interaction="voice")


def test_loading_is_independent_of_working_directory(monkeypatch, tmp_path):
    first = load_settings()
    monkeypatch.chdir(tmp_path)
    second = load_settings(Path("eurus/config/config.yaml"))
    assert first == second
    assert first.log_path == second.log_path


def test_worker_import_has_no_configuration_or_logging_effects():
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            """
from pathlib import Path
from unittest.mock import patch
import dotenv
import eurus.adapters.observability.logging as logging
with patch.object(Path, 'read_text', side_effect=AssertionError('read settings')), \
     patch.object(Path, 'open', side_effect=AssertionError('open settings')), \
     patch.object(dotenv, 'load_dotenv', side_effect=AssertionError('dotenv')), \
     patch.object(logging, 'setup_logger', side_effect=AssertionError('logging')):
    import eurus.bootstrap.worker
""",
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "options",
    [
        [],
        {"min_delay": 0},
        {"min_delay": -0.1},
        {"max_delay": float("inf")},
        {"min_delay": "SECRET"},
        {"min_delay": True},
        {"min_delay": 0.5, "max_delay": 0.4},
        {"mode": "adaptive"},
        {"mode": "SECRET"},
        {"SECRET": 1},
    ],
)
def test_endpointing_rejects_invalid_values_without_disclosing_them(options):
    with pytest.raises(ConfigurationError) as error:
        settings_from_dict({"pipeline": {"endpointing": options}})
    assert "SECRET" not in str(error.value)
    assert "pipeline.endpointing" in str(error.value)


def test_endpointing_accepts_valid_and_absent_blocks():
    from eurus.config.settings import endpointing_options

    assert endpointing_options({"min_delay": 0.25, "max_delay": 2.5}) == {
        "min_delay": 0.25,
        "max_delay": 2.5,
    }
    assert endpointing_options({"min_delay": 1}) == {"min_delay": 1}
    assert settings_from_dict({"pipeline": {}}).data["pipeline"] == {}
    assert settings_from_dict({"pipeline": {"endpointing": {"max_delay": 2}}}).data["pipeline"][
        "endpointing"
    ] == {"max_delay": 2}


@pytest.mark.parametrize(
    "options",
    [
        [],
        {"model": "SECRET"},
        {"model": "large"},
        {"language": "es-ES"},
        {"language": "SECRET"},
        {"download_root": ""},
        {"download_root": 1},
        {"prompt": ["SECRET"]},
        {"prompt": "SECRET" * 100},
        {"SECRET": "token"},
    ],
)
def test_mlx_whisper_options_reject_invalid_values_without_disclosing_them(options):
    with pytest.raises(ConfigurationError) as error:
        settings_from_dict({"pipeline": {"mlx_whisper": options}})
    assert "SECRET" not in str(error.value)
    assert "pipeline.mlx_whisper" in str(error.value)


def test_mlx_whisper_provider_defaults_and_overrides():
    from eurus.config.settings import mlx_whisper_options

    assert mlx_whisper_options({}) == {
        "model": "small",
        "download_root": "storage/models/whisper-mlx",
        "language": "es",
        "prompt": "",
    }
    custom = mlx_whisper_options({"model": "large-v3-turbo", "language": "auto"})
    assert custom["model"] == "large-v3-turbo" and custom["language"] == "auto"
    data = {"voice": {"mode": "pipeline"}, "pipeline": {"stt_provider": "mlx_whisper"}}
    assert settings_from_dict(data).data["pipeline"]["stt_provider"] == "mlx_whisper"
    with pytest.raises(ConfigurationError, match="pipeline.stt_provider"):
        settings_from_dict({"pipeline": {"stt_provider": "mlx"}})


def test_turn_detection_and_endpointing_mode():
    from eurus.config.settings import endpointing_options

    assert endpointing_options({"mode": "dynamic", "min_delay": 0.2}) == {
        "mode": "dynamic",
        "min_delay": 0.2,
    }
    assert endpointing_options({"mode": "fixed"}) == {"mode": "fixed"}
    assert "turn_detection" not in settings_from_dict({"pipeline": {}}).data["pipeline"]
    for mode in ("model", "smart_turn", "vad"):
        data = settings_from_dict({"pipeline": {"turn_detection": mode}}).data
        assert data["pipeline"]["turn_detection"] == mode
    with pytest.raises(ConfigurationError, match="pipeline.turn_detection") as error:
        settings_from_dict({"pipeline": {"turn_detection": "SECRET"}})
    assert "SECRET" not in str(error.value)


@pytest.mark.parametrize(
    "options",
    [
        {"name": ""},
        {"aliases": "SECRET"},
        {"aliases": [""]},
        {"fuzzy_threshold": 1.5},
        {"fuzzy_threshold": True},
        {"spoken_cap": 0},
        {"spoken_cap": 2.5},
        {"phrases": {"enter": ""}},
        {"phrases": {"SECRET": "x"}},
        {"SECRET": "token"},
    ],
)
def test_bridge_options_reject_invalid_configuration_without_disclosure(options):
    with pytest.raises(ConfigurationError) as error:
        settings_from_dict({"bridge": options})
    assert "SECRET" not in str(error.value) and "token" not in str(error.value)


def test_bridge_options_defaults_and_overrides():
    from eurus.config.settings import BRIDGE_PHRASES, bridge_options

    assert bridge_options({}) == {
        "name": "Eurus",
        "aliases": ["euros"],
        "fuzzy_threshold": 0.8,
        "spoken_cap": 600,
        "phrases": BRIDGE_PHRASES,
    }
    custom = bridge_options({"name": "Nova", "phrases": {"exit": "Back."}})
    assert custom["name"] == "Nova" and custom["phrases"]["exit"] == "Back."
    assert custom["phrases"]["enter"] == BRIDGE_PHRASES["enter"]
    assert settings_from_dict({"bridge": {"spoken_cap": 300}}).data["bridge"]["spoken_cap"] == 300


@pytest.mark.parametrize("options", [{"width": 0}, {"width": "1280"}, {"width": 1280, "x": 1}])
def test_screen_options_reject_invalid_configuration(options):
    with pytest.raises(ConfigurationError):
        settings_from_dict({"screen": options})


def test_place_options_default_and_validation():
    from eurus.config.settings import place_options

    assert place_options({}) == {"level": "app", "exclude": []}
    assert place_options({"level": "content", "exclude": [" Signal ", ""]}) == {
        "level": "content",
        "exclude": ["Signal"],
    }
    for bad in ({"level": "all"}, {"exclude": "Signal"}, {"exclude": [1]}, {"other": 1}):
        with pytest.raises(ConfigurationError):
            settings_from_dict({"place": bad})


def test_screen_options_default():
    from eurus.config.settings import screen_options

    assert screen_options({}) == {"width": 1280}
    assert screen_options({"width": 640}) == {"width": 640}


def test_files_options_default_and_valid():
    from eurus.config.settings import files_options

    default = {"roots": ["~"], "max_file_mb": 20, "max_image_side": 1568}
    assert files_options({}) == default
    custom = files_options({"roots": ["~/Pictures"], "max_file_mb": 1.5, "max_image_side": 800})
    assert custom == {"roots": ["~/Pictures"], "max_file_mb": 1.5, "max_image_side": 800}
    assert settings_from_dict({"files": {"max_image_side": 640}}).data["files"] == {
        "max_image_side": 640
    }


@pytest.mark.parametrize(
    ("options", "field"),
    [
        ({"max_file_mb": 0}, "files.max_file_mb"),
        ({"max_file_mb": -1}, "files.max_file_mb"),
        ({"max_file_mb": float("inf")}, "files.max_file_mb"),
        ({"max_file_mb": float("nan")}, "files.max_file_mb"),
        ({"max_file_mb": "20"}, "files.max_file_mb"),
        ({"max_image_side": 0}, "files.max_image_side"),
        ({"max_image_side": 12.5}, "files.max_image_side"),
        ({"roots": []}, "files.roots"),
        ({"roots": "~"}, "files.roots"),
        ({"roots": [3]}, "files.roots"),
        ({"roots": [" "]}, "files.roots"),
        ({"x": 1}, "files"),
    ],
)
def test_files_options_reject_invalid_configuration_naming_the_field(options, field):
    with pytest.raises(ConfigurationError, match=field):
        settings_from_dict({"files": options})


@pytest.mark.parametrize(
    "options",
    [
        {"transcript": ""},
        {"resume_limit": 0},
        {"resume_limit": "40"},
        {"other": 1},
        {"context_dir": " "},
        {"context_max_bytes": 100},
        {"context_keep": -1},
        {"context_keep": True},
        {"context_window": 0},
    ],
)
def test_conversation_options_reject_invalid_configuration(options):
    with pytest.raises(ConfigurationError):
        settings_from_dict({"conversation": options})


GUEST = {"description": "Tutor.", "instructions": "You tutor.", "llm": {"provider": "acp"}}


def test_guests_default_empty_and_valid_entries():
    from eurus.config.settings import guests_options

    assert load_settings().data["guests"] == {}  # shipped empty: no tool, no prompt text
    assert guests_options({"tutor": GUEST})["tutor"]["share_turns"] == 6
    voiced = {**GUEST, "llm": {"provider": "realtime", "voice": "cedar"}, "share_turns": 0}
    assert guests_options({"tutor": voiced})["tutor"]["llm"]["voice"] == "cedar"


@pytest.mark.parametrize(
    "guests",
    [
        [],
        {"Tutor 1": GUEST},
        {"tutor": {**GUEST, "color": "red"}},
        {"tutor": {**GUEST, "description": " "}},
        {"tutor": {k: v for k, v in GUEST.items() if k != "llm"}},
        {"tutor": {**GUEST, "llm": {"provider": "gemini"}}},
        {"tutor": {**GUEST, "llm": {"provider": "acp", "key": "x"}}},
        {"tutor": {**GUEST, "llm": {"provider": "acp", "model": ""}}},
        {"tutor": {**GUEST, "share_turns": -1}},
        {"tutor": {**GUEST, "share_turns": True}},
    ],
)
def test_guests_reject_invalid_configuration(guests):
    with pytest.raises(ConfigurationError):
        settings_from_dict({"guests": guests})


def test_conversation_options_defaults():
    from eurus.config.settings import conversation_options

    assert conversation_options({}) == {
        "transcript": "storage/conversation.json",
        "resume_limit": 400,
        "context_dir": "storage/conversations",
        "context_max_bytes": 8192,
        "context_keep": 30,
        "context_window": 20,
        "answer_wait_seconds": 10,
        "break_after_hours": 3,
    }


@pytest.mark.parametrize(
    "options",
    [
        {"auto_reply": "yes"},
        {"auto_reply": 1},
        {"auto_reply_limit": 0},
        {"auto_reply_limit": 1.5},
        {"auto_reply_limit": True},
        {"SECRET": "token"},
        "token",
    ],
)
def test_code_agents_options_reject_invalid_configuration_without_disclosure(options):
    with pytest.raises(ConfigurationError) as error:
        settings_from_dict({"code_agents": options})
    assert "SECRET" not in str(error.value) and "token" not in str(error.value)


def test_code_agents_options_defaults_and_overrides():
    from eurus.config.settings import TRUSTED_COMMANDS, code_agents_options

    default = {"auto_reply": True, "auto_reply_limit": 4, "card_model": "",
               "trusted_commands": TRUSTED_COMMANDS}  # fmt: skip
    assert code_agents_options({}) == default
    assert settings_from_dict({}).code_agents == default
    custom = settings_from_dict({"code_agents": {"auto_reply": False, "auto_reply_limit": 5}})
    assert custom.code_agents == {**default, "auto_reply": False, "auto_reply_limit": 5}


def test_trusted_commands_default_empty_and_invalid():
    from eurus.config.settings import TRUSTED_COMMANDS, code_agents_options

    assert code_agents_options({})["trusted_commands"] == TRUSTED_COMMANDS
    assert code_agents_options({"trusted_commands": []})["trusted_commands"] == []
    for bad in (["("], "pytest", [1]):
        with pytest.raises(ConfigurationError, match="code_agents.trusted_commands"):
            code_agents_options({"trusted_commands": bad})


def test_config_yaml_trusted_commands_match_the_defaults():
    import yaml

    from eurus.config.settings import TRUSTED_COMMANDS

    path = Path(__file__).parents[2] / "eurus/config/config.yaml"
    assert yaml.safe_load(path.read_text())["code_agents"]["trusted_commands"] == TRUSTED_COMMANDS


def test_cognee_is_off_and_only_searches_what_it_knows():
    assert load_settings(Path("eurus/config/config.yaml")).cognee == {"use": []}
    assert settings_from_dict({"cognee": {"use": ["notes"]}}).cognee == {"use": ["notes"]}
    for bad in ({"use": ["tasks"]}, {"use": "notes"}, {"model": "x"}):
        with pytest.raises(ConfigurationError, match="cognee"):
            settings_from_dict({"cognee": bad})


def test_context_window_resolves_by_model_default_or_unknown():
    windows = {"context_windows": {"default": 128000, "m/own": 200000}}
    pipeline = {"voice": {"mode": "pipeline"}, "pipeline": {"llm_model": "m/own"}}
    assert settings_from_dict(windows | pipeline).context_window == 200000
    other = {"voice": {"mode": "pipeline"}, "pipeline": {"llm_model": "m/other"}}
    assert settings_from_dict(windows | other).context_window == 128000
    assert settings_from_dict({}).context_window is None
    assert settings_from_dict({"context_windows": {"m/own": 1}}).context_window is None


@pytest.mark.parametrize("value", [0, -5, 1.5, "big", True])
def test_context_windows_reject_invalid_values_naming_the_key(value):
    with pytest.raises(ConfigurationError, match="context_windows.bad"):
        settings_from_dict({"context_windows": {"bad": value}})


def test_reading_options_default_and_valid():
    from eurus.config.settings import reading_options, settings_from_dict

    default = {
        "max_file_mb": 5,
        "lead_seconds": 1.0,
        "resume_delay_seconds": 1.5,
        "auto_resume": True,
    }
    assert reading_options({}) == default
    custom = reading_options(
        {
            "max_file_mb": 0.5,
            "lead_seconds": 2,
            "auto_resume": False,
            "voice": "halsey",
            "voice_path": "storage/v.safetensors",
        }
    )
    assert custom["lead_seconds"] == 2 and custom["auto_resume"] is False
    assert custom["voice"] == "halsey"
    assert settings_from_dict({"reading": {"lead_seconds": 2}}).data["reading"]


@pytest.mark.parametrize(
    ("options", "field"),
    [
        ({"max_file_mb": 0}, "reading.max_file_mb"),
        ({"lead_seconds": 0}, "reading.lead_seconds"),
        ({"lead_seconds": -1}, "reading.lead_seconds"),
        ({"resume_delay_seconds": "1"}, "reading.resume_delay_seconds"),
        ({"max_file_mb": True}, "reading.max_file_mb"),
        ({"auto_resume": "yes"}, "reading.auto_resume"),
        ({"voice": ""}, "reading.voice"),
        ({"voice_path": "storage/v.safetensors"}, "reading.voice_path"),
        ({"chunk_chars": 500}, "reading"),
    ],
)
def test_reading_options_reject_invalid_configuration_naming_the_field(options, field):
    from eurus.config.settings import ConfigurationError, settings_from_dict

    with pytest.raises(ConfigurationError, match=field):
        settings_from_dict({"reading": options})


def test_tool_context_options_default_override_and_unknown_context():
    from eurus.config.settings import tool_context_options

    default = tool_context_options({})["exclude"]
    assert default["pdf"] == ("client_content_close_by_source",)
    assert default["code"] == ("client_acp_close_panel_content",)
    custom = tool_context_options({"exclude": {"pdf": []}})["exclude"]
    assert custom["pdf"] == () and custom["code"] == default["code"]
    with pytest.raises(ConfigurationError) as error:
        settings_from_dict({"tool_contexts": {"exclude": {"fotos": ["x"]}}})
    assert str(error.value) == "tool_contexts.exclude: contexto desconocido fotos"
    with pytest.raises(ConfigurationError, match="tool_contexts.exclude.pdf"):
        tool_context_options({"exclude": {"pdf": "client_content_close"}})


def test_overrides_absent_file_changes_nothing():
    from eurus.config.overrides import OVERRIDES_PATH

    assert not OVERRIDES_PATH.exists()
    assert load_settings() == load_settings(overrides_path=OVERRIDES_PATH)


def test_overrides_layer_over_the_file_without_rewriting_it(tmp_path):
    from eurus.config.overrides import OVERRIDES_PATH, load_overrides, write_overrides

    before = CONFIG_PATH.read_bytes()
    write_overrides({"pipeline": {"phonon": {"voice": "halsey"}}})
    assert load_overrides() == {"pipeline": {"phonon": {"voice": "halsey"}}}
    settings = load_settings()
    assert settings.data["pipeline"]["phonon"]["voice"] == "halsey"
    # Siblings of the overridden key and every other section stay as in config.yaml.
    base = load_settings(overrides_path=tmp_path / "none.yaml")
    assert settings.data["pipeline"]["phonon"]["model"] == base.data["pipeline"]["phonon"]["model"]
    assert settings.data["bridge"] == base.data["bridge"]
    assert CONFIG_PATH.read_bytes() == before
    assert OVERRIDES_PATH.exists()


def test_overrides_broken_yaml_fails_naming_the_file_without_disclosure():
    from eurus.config.overrides import OVERRIDES_PATH

    OVERRIDES_PATH.write_text("pipeline: [SECRET\n")
    with pytest.raises(ConfigurationError) as error:
        load_settings()
    assert "config.overrides" in str(error.value)
    assert "SECRET" not in str(error.value)


def test_overrides_invalid_value_names_setting_and_file():
    from eurus.config.overrides import write_overrides

    write_overrides({"pipeline": {"tts_provider": "SECRET"}})
    with pytest.raises(ConfigurationError) as error:
        load_settings()
    assert str(error.value).startswith("pipeline.tts_provider")
    assert "config.overrides.yaml" in str(error.value)
    assert "SECRET" not in str(error.value)


def test_set_override_round_trip_leaves_file_as_it_was():
    from eurus.config.overrides import (
        OVERRIDES_PATH,
        load_overrides,
        set_override,
        write_overrides,
    )

    before = CONFIG_PATH.read_bytes()
    saved = set_override({}, "pipeline.phonon.voice", "halsey")
    write_overrides(saved)
    assert load_overrides() == {"pipeline": {"phonon": {"voice": "halsey"}}}
    saved = set_override(saved, "pipeline.phonon.voice", None)
    assert saved == {}  # emptied sections are pruned
    write_overrides(saved)
    assert not OVERRIDES_PATH.exists()
    assert CONFIG_PATH.read_bytes() == before


def test_wake_word_options_defaults_disabled_and_invalid_threshold():
    from eurus.config.settings import wake_word_options

    defaults = settings_from_dict({}).wake_word
    assert defaults == {
        "enabled": True,
        "model_path": "storage/models/wakeword/eurus.onnx",
        "threshold": 0.5,
        "sleep_after_seconds": 120,
        "reply_window_seconds": 15,
    }
    off = settings_from_dict({"pipeline": {"wake_word": {"enabled": False}}}).wake_word
    assert off["enabled"] is False and off["threshold"] == 0.5
    with pytest.raises(ConfigurationError, match=r"pipeline\.wake_word\.threshold"):
        settings_from_dict({"pipeline": {"wake_word": {"threshold": 1.5}}})
    with pytest.raises(ConfigurationError, match=r"pipeline\.wake_word\.enabled"):
        wake_word_options({"enabled": "yes"})
    with pytest.raises(ConfigurationError, match=r"pipeline\.wake_word\.sleep_after_seconds"):
        wake_word_options({"sleep_after_seconds": 0})


def test_projects_dir_default_relative_and_invalid():
    assert settings_from_dict({}).projects_dir == PACKAGE_DIR / "memory/projects"
    custom = settings_from_dict({"projects": {"dir": "storage/fichas"}}).projects_dir
    assert custom == PROJECT_DIR / "storage/fichas"
    assert (
        settings_from_dict({"projects": {"dir": "/tmp/fichas"}}).projects_dir
        == Path("/tmp/fichas").resolve()
    )
    for bad in ({"dir": ""}, {"dir": 3}, {"folder": "x"}):
        with pytest.raises(ConfigurationError, match="projects"):
            settings_from_dict({"projects": bad})


@pytest.mark.parametrize(
    ("key", "good", "bad"), [("llm_effort", "none", "mucho"), ("llm_max_tokens", 4096, 20)]
)
def test_brain_limits(key, good, bad):
    data = {"voice": {"mode": "pipeline"}, "pipeline": {"llm_provider": "acp", key: good}}
    settings_from_dict(data)
    settings_from_dict({**data, "pipeline": {"llm_provider": "acp", key: None}})
    with pytest.raises(ConfigurationError, match=f"pipeline.{key}"):
        settings_from_dict({**data, "pipeline": {"llm_provider": "acp", key: bad}})


def test_reasoning_off_only_where_the_model_can():
    from eurus.config.reasoning import resolve, thinking_off

    assert thinking_off("anthropic/claude-haiku-5.5") == "disabled"
    assert resolve("haiku", None) == "none" and resolve("opus", None) == "low"
    assert resolve("opus", "none") == "low" and resolve("haiku", "high") == "high"
    assert resolve(None, None) == "low"


def test_acp_provider_defaults_without_keys(monkeypatch):
    from eurus.config.settings import acp_llm_options

    for key in ("EURUS_OPENAI_API_KEY", "EURUS_OPENROUTER_API_KEY", "EURUS_ANTHROPIC_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    data = {
        "voice": {"mode": "pipeline"},
        "pipeline": {"llm_provider": "acp", "tts_provider": "phonon"},
    }
    settings_from_dict(data).validate_credentials()
    assert acp_llm_options({}) == {"profile": "Claude Code", "verbosity": None, "timeout": 30}
    other = {**data, "pipeline": {**data["pipeline"], "acp": {"profile": "Codex", "timeout": 60}}}
    assert settings_from_dict(other).data["pipeline"]["acp"]["profile"] == "Codex"
    from eurus.config.remote import credential_status

    assert not any(
        c["required"]
        for c in credential_status(data)
        if "OPENAI" in c["name"] or "ANTHROPIC" in c["name"] or "OPENROUTER" in c["name"]
    )


@pytest.mark.parametrize(
    ("acp", "key"),
    [
        ({"profile": ""}, "pipeline.acp.profile"),
        ({"timeout": 0}, "pipeline.acp.timeout"),
        ({"verbosity": "x"}, "pipeline.acp.verbosity"),
        ({"x": 1}, "pipeline.acp"),
    ],
)
def test_acp_options_reject_invalid(acp, key):
    data = {"voice": {"mode": "pipeline"}, "pipeline": {"llm_provider": "acp", "acp": acp}}
    with pytest.raises(ConfigurationError, match=key):
        settings_from_dict(data)


def test_acp_rejected_as_tool_scripts_judge():
    with pytest.raises(ConfigurationError, match="tool_scripts.judge.provider"):
        settings_from_dict({"tool_scripts": {"judge": {"provider": "acp", "model": "m"}}})


def test_mailbox_options_absent_section_changes_nothing_and_invalid_is_rejected():
    from eurus.config.settings import mailbox_options

    assert mailbox_options({}) == {"sources": {}, "focus_window": 120.0}
    assert settings_from_dict({}).mailbox == mailbox_options({})
    ok = {"sources": {"acp": {"hold": 2, "kinds": {"subagent_started": {"expires": 20}}}}}
    assert mailbox_options(ok)["sources"]["acp"] == {
        "hold": 2.0,
        "kinds": {"subagent_started": {"expires": 20.0}},
    }
    assert mailbox_options({"focus_window": 0})["focus_window"] == 0.0
    for bad in (
        {"other": 1},
        {"focus_window": -1},
        {"sources": {"acp": {"hold": -1}}},
        {"sources": {"acp": {"x": 1}}},
    ):
        with pytest.raises(ConfigurationError):
            settings_from_dict({"mailbox": bad})
