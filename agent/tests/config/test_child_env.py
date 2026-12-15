from eurus.config import settings


def test_child_env_drops_dotenv_keys(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("EURUS_ANTHROPIC_API_KEY=x\nEURUS_OPENROUTER_API_KEY=y\n")
    monkeypatch.setattr(settings, "PROJECT_DIR", tmp_path)
    monkeypatch.setenv("EURUS_ANTHROPIC_API_KEY", "x")
    monkeypatch.setenv("EURUS_OPENROUTER_API_KEY", "y")
    monkeypatch.setenv("HOME_TEST_VAR", "keep")
    env = settings.child_env()
    assert "EURUS_ANTHROPIC_API_KEY" not in env and "EURUS_OPENROUTER_API_KEY" not in env
    assert env["HOME_TEST_VAR"] == "keep"
