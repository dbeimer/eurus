"""Behaviour evals with the real LLM: run on demand, never part of `uv run pytest`.

    uv run --no-sync python -m pytest evals/ -v
    EURUS_EVAL_MODEL=<modelo> uv run --no-sync python -m pytest evals/ -v

`EURUS_EVAL_PROVIDER` / `EURUS_EVAL_MODEL` replace `pipeline.llm_provider` / `llm_model` of
config.yaml for the run, to compare models. See docs/agent-testing.md.
"""

import os

import pytest

from eurus.config.settings import load_settings, settings_from_dict


@pytest.fixture(scope="session")
def llm_config() -> dict:
    """config.yaml with the eval overrides; a missing credential fails here, as a setup error."""
    data = load_settings(environment=True, resolve_mcp_env=False).data
    pipeline = dict(data.get("pipeline", {}))
    if os.getenv("EURUS_EVAL_PROVIDER"):
        pipeline["llm_provider"] = os.environ["EURUS_EVAL_PROVIDER"]
    if os.getenv("EURUS_EVAL_MODEL"):
        pipeline["llm_model"] = os.environ["EURUS_EVAL_MODEL"]
    config = {**data, "voice": {"mode": "pipeline"}, "pipeline": pipeline, "mcp": {}}
    settings_from_dict(config, resolve_mcp_env=False).validate_credentials(interaction="text")
    print(f"\neval model: {pipeline.get('llm_provider')} / {pipeline.get('llm_model')}")
    return config
