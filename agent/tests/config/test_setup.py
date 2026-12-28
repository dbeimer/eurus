import pytest
import yaml

from eurus.config.settings import ConfigurationError
from eurus.config.setup import get, put


def test_setup_writes_only_changes_and_keys(tmp_path):
    overrides, env = tmp_path / "o.yaml", tmp_path / ".env"
    (tmp_path / ".env.example").write_text("HF_TOKEN=\n")
    put(
        {"pipeline.tts_provider": "macos_tts", "voice.mode": "pipeline"},
        {"EURUS_ANTHROPIC_API_KEY": "sk-1", "HF_TOKEN": ""},
        overrides_path=overrides,
        env_path=env,
    )
    assert yaml.safe_load(overrides.read_text()) == {"pipeline": {"tts_provider": "macos_tts"}}
    assert "EURUS_ANTHROPIC_API_KEY=sk-1" in env.read_text()
    assert get(env)["keys"]["EURUS_ANTHROPIC_API_KEY"] is True
    assert get(env)["keys"]["HF_TOKEN"] is False


def test_setup_refuses_invalid_values(tmp_path):
    with pytest.raises(ConfigurationError):
        put({"pipeline.stt_provider": "nope"}, {}, overrides_path=tmp_path / "o.yaml")
    with pytest.raises(ConfigurationError):
        put({"llm.api_key": "x"}, {}, overrides_path=tmp_path / "o.yaml")
    assert not (tmp_path / "o.yaml").exists()


def test_setup_saves_each_engine_voice(tmp_path):
    overrides = tmp_path / "o.yaml"
    put(
        {
            "pipeline.phonon.voice": "jarvis",
            "pipeline.elevenlabs.voice_id": "abc",
            "pipeline.tts_voice": "nova",
        },
        {},
        overrides_path=overrides,
    )
    saved = yaml.safe_load(overrides.read_text())["pipeline"]
    assert saved["phonon"] == {
        "voice": "jarvis",
        "voice_path": "storage/models/phonon-voices/jarvis.safetensors",
    }
    assert saved["elevenlabs"] == {"voice_id": "abc"} and saved["tts_voice"] == "nova"
