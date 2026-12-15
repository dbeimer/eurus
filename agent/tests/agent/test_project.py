import yaml

from eurus.agent.prompts import build_instructions
from eurus.config.paths import PACKAGE_DIR, PROJECT_DIR
from eurus.tools.skills_tool import _iter_skills


def test_runtime_config_uses_the_pipeline() -> None:
    config = yaml.safe_load((PACKAGE_DIR / "config" / "config.yaml").read_text())

    assert config["voice"]["mode"] == "pipeline"
    pipeline = config["pipeline"]
    assert pipeline["stt_provider"] and pipeline["llm_provider"] and pipeline["tts_provider"]


def test_prompt_uses_eurus_identity() -> None:
    instructions = build_instructions()

    assert "# Eurus" in instructions
    assert "You are Eurus" in instructions


def test_bundled_skills_are_available() -> None:
    skill_names = {skill["_folder"] for skill in _iter_skills()}

    assert skill_names == {
        "aerospace-control",
        "deploy-nginx",
        "git-commit-conventional",
        "python-uv-setup",
        "open-warp-terminal",
        "copiar_mover_archivos_mac",
        "extraer_audio_personaje",
        "read-pdf-macos",
        "diagnostico_espacio",
        "limpieza_regenerables_mac",
        "exponer-puerto-ngrok",
    }


def test_environment_template_contains_required_keys() -> None:
    keys = {
        line.split("=", 1)[0]
        for line in (PROJECT_DIR / ".env.example").read_text().splitlines()
        if "=" in line
    }

    assert keys == {
        "EURUS_OPENAI_API_KEY",
        "EURUS_OPENROUTER_API_KEY",
        "EURUS_ANTHROPIC_API_KEY",
        "EURUS_ELEVENLABS_API_KEY",
        "EURUS_UNSLOTH_API_KEY",
        "EURUS_OTEL_ENDPOINT",
        "HF_TOKEN",
        "LIVEKIT_URL",
        "LIVEKIT_API_KEY",
        "LIVEKIT_API_SECRET",
    }
