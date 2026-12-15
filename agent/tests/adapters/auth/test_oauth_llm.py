import json
import time
from unittest.mock import AsyncMock

import pytest

from eurus.adapters.auth.openai_oauth import OAuthTokens


@pytest.mark.asyncio
async def test_oauth_reads_valid_token_without_network(tmp_path):
    path = tmp_path / "tokens.json"
    path.write_text(json.dumps({"access_token": "test-token", "expires_at": time.time() + 3600}))
    assert await OAuthTokens(path).token() == "test-token"


@pytest.mark.asyncio
async def test_missing_or_expired_credentials_explain_login(tmp_path):
    path = tmp_path / "tokens.json"
    with pytest.raises(RuntimeError, match="openai-login"):
        await OAuthTokens(path).token()
    path.write_text(json.dumps({"access_token": "expired", "expires_at": 0}))
    with pytest.raises(RuntimeError, match="openai-login"):
        await OAuthTokens(path).token()


@pytest.mark.asyncio
async def test_oauth_selects_responses_and_closes_client(monkeypatch):
    from eurus.adapters.auth import openai_oauth as oauth_llm

    monkeypatch.setattr(OAuthTokens, "token", AsyncMock(return_value="test-token"))
    engine = type("Engine", (), {})()
    engine.aclose = AsyncMock()
    client = type("Client", (), {"close": AsyncMock()})()
    captured = {}

    def create(**kwargs):
        captured.update(kwargs)
        return engine

    monkeypatch.setattr(oauth_llm, "AsyncOpenAI", lambda **kwargs: client)
    monkeypatch.setattr(oauth_llm.livekit_openai.responses, "LLM", create)
    result = await oauth_llm.create_oauth_llm("account-model")
    assert captured["prompt_cache_breakpoints"] is False
    assert captured["store"] is False
    assert captured["use_websocket"] is False
    assert captured["model"] == "account-model"
    await result.aclose()
    client.close.assert_awaited_once()


def test_interactive_configuration_preserves_other_settings(monkeypatch, tmp_path):
    import yaml

    from eurus.adapters.auth import setup as oauth_setup

    path = tmp_path / "config.yaml"
    source = oauth_setup.CONFIG_PATH.read_text()
    path.write_text(source)
    before = yaml.safe_load(source)
    monkeypatch.setattr(oauth_setup, "CONFIG_PATH", path)
    oauth_setup.configure("account-model")
    after = yaml.safe_load(path.read_text())
    assert after["voice"]["mode"] == "pipeline"
    assert after["pipeline"]["llm_provider"] == "openai_oauth"
    assert after["pipeline"]["llm_model"] == "account-model"
    changed = {"llm_provider", "llm_model"}
    rest = {k: v for k, v in after["pipeline"].items() if k not in changed}
    assert rest == {k: v for k, v in before["pipeline"].items() if k not in changed}
    assert {k: v for k, v in after.items() if k not in ("voice", "pipeline")} == {
        k: v for k, v in before.items() if k not in ("voice", "pipeline")
    }
