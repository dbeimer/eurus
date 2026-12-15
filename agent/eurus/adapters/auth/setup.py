"""OAuth setup services: validation, credential persistence and runtime configuration."""

import json
import os
import re
import tempfile

import httpx2 as httpx
import yaml

from eurus.adapters.auth.openai_oauth import TOKEN_PATH
from eurus.config.paths import CONFIG_PATH


def save_token(data):
    TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", dir=TOKEN_PATH.parent, delete=False) as f:
            temporary = f.name
            os.chmod(temporary, 0o600)
            json.dump(data, f)
        os.replace(temporary, TOKEN_PATH)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


async def available_models(token):
    async with httpx.AsyncClient() as client:
        response = await client.get(
            "https://api.openai.com/v1/models",
            headers={"Authorization": f"Bearer {token}"},
            timeout=30,
        )
    if response.status_code != 200:
        raise RuntimeError(f"No se pudo validar el acceso OAuth (HTTP {response.status_code}).")
    data = response.json()
    return [
        m["slug"] for m in data.get("models", []) if m.get("visibility") == "list" and m.get("slug")
    ]


def configure(model):
    source = CONFIG_PATH.read_text()
    config = yaml.safe_load(source)
    config.setdefault("voice", {})["mode"] = "pipeline"
    config.setdefault("pipeline", {}).update(llm_provider="openai_oauth", llm_model=model)
    # Preserve existing comments and all unrelated settings in this repository's YAML.
    for section, values in {
        "voice": {"mode": "pipeline"},
        "pipeline": {"llm_provider": "openai_oauth", "llm_model": model},
    }.items():
        match = re.search(rf"(?m)^{section}:\s*\n(?:[ \t].*\n|\n)*", source)
        if not match:
            raise RuntimeError(f"Falta la sección {section} en config.yaml")
        block = match.group()
        for key, value in values.items():
            line = f"  {key}: {json.dumps(value)}"
            pattern = rf"(?m)^  {key}:.*$"
            block = (
                re.sub(pattern, lambda _: line, block)
                if re.search(pattern, block)
                else (block + line + "\n")
            )
        source = source[: match.start()] + block + source[match.end() :]
    assert yaml.safe_load(source) == config
    CONFIG_PATH.write_text(source)
