import pytest

from eurus.config.settings import (
    ConfigurationError,
    macos_stt_options,
    macos_tts_options,
    settings_from_dict,
)


def test_defaults():
    assert macos_stt_options({}) == {
        "binary_path": "storage/bin/stt-helper",
        "locale": "es-MX",
        "model": "dictation",
        "vocabulary": [],
        "startup_timeout_seconds": 30,
    }
    tts = macos_tts_options({})
    assert (tts["voice"], tts["language"], tts["rate"], tts["pitch"]) == ("Paulina", "es", 0.5, 1.0)
    assert tts["segment_chars"] == 120


@pytest.mark.parametrize(
    "options",
    [
        {"SECRET": 1},
        {"model": "SECRET"},
        {"locale": "SECRET"},
        {"locale": "es_MX"},
        {"vocabulary": "SECRET"},
        {"vocabulary": ["ok", ""]},
        {"vocabulary": [1]},
        {"binary_path": ""},
        {"startup_timeout_seconds": 0},
    ],
)
def test_stt_rejects_invalid_values_without_disclosing_them(options):
    with pytest.raises(ConfigurationError) as error:
        settings_from_dict({"pipeline": {"macos_stt": options}})
    assert "SECRET" not in str(error.value) and "pipeline.macos_stt" in str(error.value)


@pytest.mark.parametrize(
    "options",
    [
        {"SECRET": 1},
        {"rate": 1.5},
        {"rate": -0.1},
        {"pitch": 0.1},
        {"pitch": 2.5},
        {"rate": True},
        {"language": "SECRET"},
        {"voice": " "},
        {"segment_chars": 15},
        {"segment_chars": 121},
        {"segment_timeout_ms": 0},
        {"segment_timeout_ms": 1001},
    ],
)
def test_tts_rejects_invalid_values_without_disclosing_them(options):
    with pytest.raises(ConfigurationError) as error:
        settings_from_dict({"pipeline": {"macos_tts": options}})
    assert "SECRET" not in str(error.value) and "pipeline.macos_tts" in str(error.value)


def test_valid_values_pass_and_providers_are_accepted():
    settings_from_dict(
        {
            "voice": {"mode": "pipeline"},
            "pipeline": {
                "stt_provider": "macos_stt",
                "tts_provider": "macos_tts",
                "macos_stt": {"model": "transcriber", "locale": "es", "vocabulary": ["Eurus"]},
                "macos_tts": {"rate": 0.4, "pitch": 1.5, "segment_chars": 40},
            },
        }
    )
