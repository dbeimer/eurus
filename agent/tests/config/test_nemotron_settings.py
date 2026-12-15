import pytest

from eurus.config.settings import (
    ConfigurationError,
    nemotron_options,
    settings_from_dict,
)


@pytest.mark.parametrize("provider", ["mlx_whisper", "nemotron"])
def test_stt_selection_preserves_input_and_defaults(provider):
    data = {"pipeline": {"stt_provider": provider, "mlx_whisper": {"model": "small"}}}
    assert settings_from_dict(data).data == data
    assert settings_from_dict({}).data == {}
    assert nemotron_options({})["language"] == "es-ES"
    assert nemotron_options({})["right_context"] == 1
    assert nemotron_options({"right_context": -1})["right_context"] == -1
    assert nemotron_options({})["hotword_boost"] == 10
    assert nemotron_options({"hotword_boost": 0})["hotword_boost"] == 0


@pytest.mark.parametrize(
    "url", ["http://127.0.0.1:8080", "http://[::1]:8080/", "http://localhost:80"]
)
@pytest.mark.parametrize("validate", [nemotron_options])
def test_only_loopback_without_dns(url, validate):
    options = validate({"base_url": url})
    assert "localhost" not in options["base_url"]


@pytest.mark.parametrize(
    "options",
    [
        [],
        {"SECRET": 1},
        {"language": []},
        {"language": "SECRET"},
        {"timeout_seconds": True},
        {"timeout_seconds": 0},
        {"timeout_seconds": -1},
        {"timeout_seconds": float("nan")},
        {"timeout_seconds": float("inf")},
        {"right_context": 5},
        {"right_context": 14},
        {"right_context": True},
        {"hotword_boost": -1},
        {"hotword_boost": True},
        {"hotword_boost": "10"},
        {"hotword_boost": float("inf")},
        *(
            {"base_url": url}
            for url in [
                None,
                [],
                "https://localhost",
                "http://example.com",
                "http://192.168.1.1",
                "http://127.0.0.1.evil",
                "http://user:SECRET@localhost",
                "http://localhost/path",
                "http://localhost?SECRET",
                "http://localhost#SECRET",
                "http://localhost:0",
                "http://localhost:65536",
                "http://localhost:SECRET",
                "http://[invalid]",
                " http://localhost",
                "http://local\nhost",
            ]
        ),
    ],
)
@pytest.mark.parametrize("provider", ["nemotron"])
def test_invalid_nemotron_options_do_not_disclose_values(options, provider):
    with pytest.raises(ConfigurationError) as error:
        settings_from_dict({"pipeline": {provider: options}})
    assert "SECRET" not in str(error.value)


def test_unknown_stt_provider_rejected():
    with pytest.raises(ConfigurationError, match="stt_provider"):
        settings_from_dict({"pipeline": {"stt_provider": "unknown"}})
