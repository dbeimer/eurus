import json

import pytest
import yaml

from eurus.config import overrides, schema
from eurus.config.overrides import load_overrides, write_overrides
from eurus.config.paths import CONFIG_PATH
from eurus.config.remote import AgentConfig, credential_status


def test_every_config_key_is_described_or_read_only():
    data = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    missing = [
        path
        for path, _ in schema.leaves(data)
        if path not in schema.BY_PATH and not schema.readonly_section(path)
    ]
    assert missing == []
    # Paths that launch programs or point at files are read-only.
    for path in (
        "pipeline.macos_stt.binary_path",
        "pipeline.phonon.voice_path",
        "pipeline.phonon.model_path",
        "pipeline.mlx_whisper.download_root",
        "conversation.transcript",
        "conversation.context_dir",
        "reading.voice_path",
        "pipeline.wake_word.model_path",
    ):
        assert schema.BY_PATH[path].readonly, path
    assert schema.readonly_section("mcp.servers.filesystem.command")
    assert schema.readonly_section("logging.file")
    assert schema.BY_PATH["pipeline.tts_provider"].apply == "live"
    assert schema.BY_PATH["pipeline.llm_provider"].apply == "session"
    assert schema.BY_PATH["projects.dir"].apply == "session"  # a Markdown folder, editable
    assert schema.BY_PATH["code_agents.auto_reply_limit"].apply == "live"


def test_credentials_report_state_and_need_without_values(monkeypatch):
    data = {"voice": {"mode": "pipeline"}, "pipeline": {"llm_provider": "openrouter"}}
    monkeypatch.delenv("EURUS_OPENROUTER_API_KEY", raising=False)
    status = {c["name"]: c for c in credential_status(data)}
    assert status["EURUS_OPENROUTER_API_KEY"] == {
        "name": "EURUS_OPENROUTER_API_KEY",
        "set": False,
        "required": True,
    }
    assert status["EURUS_ELEVENLABS_API_KEY"]["required"] is False
    monkeypatch.setenv("EURUS_OPENROUTER_API_KEY", "HIDDEN-VALUE")
    status = credential_status(data)
    assert next(c for c in status if c["name"] == "EURUS_OPENROUTER_API_KEY")["set"] is True
    assert "HIDDEN" not in json.dumps(status)


def test_get_config_publishes_schema_values_origin_and_hides_mcp_secrets():
    write_overrides({"pipeline": {"phonon": {"voice": "halsey"}}})
    config = AgentConfig()
    pages, offset = [], 0
    while offset is not None:  # the client walks the pages the same way
        pages.append(config.get(offset))
        assert len(json.dumps(pages[-1])) < 15_000  # LiveKit RPC payload cap
        offset = pages[-1]["next"]
    assert len(pages) > 1
    payload = {"schema": [], "values": {}, "origin": {}, **pages[0]}
    payload["schema"] = [f for page in pages for f in page["schema"]]
    for page in pages:
        payload["values"].update(page["values"])
        payload["origin"].update(page["origin"])
    assert {"schema", "values", "origin", "credentials", "pendingRestart"} <= payload.keys()
    assert payload["values"]["pipeline.phonon.voice"] == "halsey"
    assert payload["origin"]["pipeline.phonon.voice"] == "client"
    assert payload["origin"]["pipeline.tts_provider"] == "file"
    assert payload["origin"]["bridge.phrases.enter"] == "default"
    paths = [f["path"] for f in payload["schema"]]
    assert "mcp.servers.filesystem.command" in paths
    assert not any("headers_from_env" in p or p.endswith(".env") for p in paths)
    assert all(f["readonly"] for f in payload["schema"] if f["path"].startswith("mcp."))


def test_set_config_valid_change_is_saved_and_applied():
    config = AgentConfig()
    seen = {}
    config.appliers["code_agents"] = lambda options: seen.update(options)
    reply = config.set({"code_agents.auto_reply_limit": 3})
    assert reply == {"ok": True, "applied": ["code_agents.auto_reply_limit"], "pendingRestart": []}
    assert seen["auto_reply_limit"] == 3 and seen["auto_reply"] is True
    assert load_overrides() == {"code_agents": {"auto_reply_limit": 3}}
    reply = config.set({"projects.dir": "storage/fichas"})
    assert reply == {"ok": True, "applied": [], "pendingRestart": ["projects.dir"]}


def test_the_notes_apply_live_and_only_a_vault_can_be_chosen(tmp_path):
    config, seen = AgentConfig(), []
    config.appliers["notes"] = seen.append
    assert config.set({"notes.enabled": False})["applied"] == ["notes.enabled"]
    reply = config.set({"notes.vault": str(tmp_path)})
    assert (reply["ok"], reply["setting"]) == (False, "notes.vault")
    (tmp_path / ".obsidian").mkdir()
    assert config.set({"notes.vault": str(tmp_path)})["ok"]
    assert config.set({"notes.vault": None})["ok"]
    assert seen == [
        {"enabled": False, "vault": ""},
        {"enabled": False, "vault": str(tmp_path)},
        {"enabled": False, "vault": ""},
    ]


@pytest.mark.parametrize(
    "changes, error, setting",
    [
        ({"pipeline.tts_provider": "inexistente"}, "invalid", "pipeline.tts_provider"),
        (
            {"pipeline.macos_stt.binary_path": "/bin/sh"},
            "read_only",
            "pipeline.macos_stt.binary_path",
        ),
        ({"mcp.servers.filesystem.command": "sh"}, "read_only", "mcp.servers.filesystem.command"),
        ({"EURUS_OPENROUTER_API_KEY": "x"}, "unknown_setting", "EURUS_OPENROUTER_API_KEY"),
        ({"code_agents.auto_reply_limit": 0}, "invalid", "code_agents.auto_reply_limit"),
        ({"code_agents.auto_reply_limit": "3"}, "invalid", "code_agents.auto_reply_limit"),
    ],
)
def test_set_config_rejects_without_saving(changes, error, setting):
    reply = AgentConfig().set(changes)
    assert reply["ok"] is False and reply["error"] == error and reply["setting"] == setting
    assert not overrides.OVERRIDES_PATH.exists()


def test_set_config_is_all_or_nothing_and_null_resets():
    config = AgentConfig()
    reply = config.set(
        {"bridge.name": "Eurus", "screen.width": 640, "pipeline.tts_provider": "nope"}
    )
    assert reply["ok"] is False and reply["setting"] == "pipeline.tts_provider"
    assert not overrides.OVERRIDES_PATH.exists()
    reply = config.set({"pipeline.tts_provider": "macos_tts"})
    assert reply == {"ok": True, "applied": [], "pendingRestart": ["pipeline.tts_provider"]}
    assert config.get()["pendingRestart"] == ["pipeline.tts_provider"]
    reply = config.set({"pipeline.tts_provider": None})
    assert reply["ok"] is True
    assert not overrides.OVERRIDES_PATH.exists()
    assert config.get()["origin"]["pipeline.tts_provider"] == "file"
    # A sibling constraint names the setting that broke, not the one sent.
    reply = config.set({"pipeline.endpointing.max_delay": 0.1})
    assert reply["ok"] is False and reply["setting"] == "pipeline.endpointing.max_delay"
    assert "SECRET" not in json.dumps(reply)


def test_when_names_a_published_setting_and_one_of_its_values():
    for f in schema.FIELDS:
        for path, value in f.when:
            target = schema.BY_PATH[path]
            assert target.type in ("choice", "boolean"), f.path
            assert value in (target.choices or (True, False)), f.path


def test_advanced_marks_the_technical_settings_and_is_published_only_when_true():
    assert schema.ADVANCED <= schema.BY_PATH.keys()  # no stale path in the list
    assert schema.BY_PATH["pipeline.vad.activation_threshold"].to_json()["advanced"] is True
    assert schema.BY_PATH["pipeline.wake_word.model_path"].advanced  # read-only paths too
    assert "advanced" not in schema.BY_PATH["pipeline.wake_word.enabled"].to_json()
    # Every section keeps something in plain sight, except those that are only technical.
    for f in schema.FIELDS:
        if f.section != "Pantalla":
            assert any(not g.advanced for g in schema.FIELDS if g.section == f.section), f.section


def test_every_page_fits_a_livekit_rpc_payload():
    config, offset = AgentConfig(), 0
    while offset is not None:
        page = config.get(offset)
        assert len(json.dumps(page, ensure_ascii=False).encode()) < 15 * 1024
        offset = page["next"]


def test_phonon_voice_is_chosen_from_the_voice_files_and_sets_its_path(tmp_path, monkeypatch):
    from eurus.config import remote

    (tmp_path / "halsey.safetensors").touch()
    (tmp_path / "jarvis.safetensors").touch()
    monkeypatch.setattr(remote, "VOICE_DIR", str(tmp_path))
    config = AgentConfig()
    field = next(
        f
        for f in config.get(0)["schema"] + config.get(40)["schema"] + config.get(80)["schema"]
        if f["path"] == "pipeline.phonon.voice"
    )
    assert field["type"] == "choice" and {"halsey", "jarvis"} <= set(field["choices"])

    assert config.set({"pipeline.phonon.voice": "otra"})["error"] == "invalid"
    assert config.set({"pipeline.phonon.voice": "halsey"})["ok"]
    phonon = load_overrides()["pipeline"]["phonon"]
    assert phonon == {"voice": "halsey", "voice_path": f"{tmp_path}/halsey.safetensors"}
