import json

import pytest

from eurus.config.settings import ConfigurationError, load_settings, tool_scripts_options


def _yaml(tmp_path, text="voice:\n  mode: pipeline\n"):
    path = tmp_path / "config.yaml"
    path.write_text(text)
    return path


def _load(tmp_path, saved=None, text="voice:\n  mode: pipeline\n"):
    overlay = tmp_path / "settings.json"
    if saved is not None:
        overlay.write_text(saved if isinstance(saved, str) else json.dumps(saved))
    return load_settings(
        _yaml(tmp_path, text),
        overrides_path=tmp_path / "none.yaml",
        settings_path=overlay,
    )


def test_default_is_disabled(tmp_path):
    assert _load(tmp_path).tool_scripts["enabled"] is False
    assert tool_scripts_options({})["keep_days"] == 14


def test_voice_override_applied(tmp_path):
    text = "tool_scripts:\n  enabled: false\n"
    assert _load(tmp_path, {"tool_scripts.enabled": True}, text).tool_scripts["enabled"] is True


def test_invalid_override_names_setting_and_file(tmp_path):
    with pytest.raises(ConfigurationError, match=r"tool_scripts\.enabled.*settings\.json"):
        _load(tmp_path, {"tool_scripts.enabled": "quizás"})


def test_unregistered_key_is_ignored_with_warning(tmp_path, caplog):
    with caplog.at_level("WARNING"):
        settings = _load(tmp_path, {"viejo.ajuste": 1})
    assert "viejo.ajuste" in caplog.text
    assert "viejo" not in settings.data


def test_broken_file_is_a_configuration_error(tmp_path):
    with pytest.raises(ConfigurationError, match="settings.json"):
        _load(tmp_path, "{no json")


def test_tool_scripts_options_validate():
    with pytest.raises(ConfigurationError):
        tool_scripts_options({"keep_days": 0})
    with pytest.raises(ConfigurationError):
        tool_scripts_options({"judge": {"provider": "nada"}})
    judge = tool_scripts_options({"judge": {"provider": "anthropic", "model": "claude-haiku-5-5"}})
    assert judge["judge"] == {"provider": "anthropic", "model": "claude-haiku-5-5"}
