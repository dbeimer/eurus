import json
import os
from datetime import date

import pytest
from livekit.agents import function_tool, llm

from eurus.agent import dataset


@pytest.fixture(autouse=True)
def recording(monkeypatch):
    """On for these tests (off by default), with fresh counters."""
    monkeypatch.setattr(dataset, "OPTIONS", {"enabled": True, "keep_days": 0, "max_mb": 500})
    monkeypatch.setattr(dataset, "_size", None)
    monkeypatch.setattr(dataset, "_warned", False)


@function_tool
async def get_time() -> str:
    """Current time."""
    return "12:00"


def _ctx(user="¿Qué hora es?", system="Eres Eurus."):
    ctx = llm.ChatContext()
    ctx.add_message(role="system", content=system)
    ctx.add_message(role="user", content=user)
    return ctx


def test_record_roundtrip():
    tmp_path = dataset.DIR  # tests/conftest.py points it at tmp_path
    ctx = _ctx()
    call = llm.FunctionToolCall(name="get_time", arguments="{}", call_id="c1")
    dataset.record(ctx, [get_time], "Un momento.", [call])
    dataset.record(ctx, [get_time], "Son las 12.", [], interrupted=True)

    (day,) = tmp_path.glob("*.jsonl")
    assert len(list((tmp_path / "prompts").iterdir())) == 1  # system prompt stored once
    first, second = dataset.load(day)
    assert [m["role"] for m in first["messages"]] == ["system", "user", "assistant"]
    assert first["messages"][0]["content"] == "Eres Eurus."
    assert first["messages"][-1]["tool_calls"][0]["function"]["name"] == "get_time"
    assert first["tools"][0]["function"]["name"] == "get_time"
    assert second["interrupted"] and second["messages"][-1]["content"] == "Son las 12."
    assert json.loads(day.read_text().splitlines()[0])["system"] == first["system"]
    for path in (day, *(tmp_path / "prompts").iterdir(), *(tmp_path / "tools").iterdir()):
        assert os.stat(path).st_mode & 0o777 == 0o600


def test_off_writes_nothing():
    dataset.configure({"enabled": False})
    dataset.record(_ctx(), [get_time], "Son las 12.", [])
    assert not dataset.DIR.exists()


SECRETS = [
    "sk-proj-abcdefghijklmnop1234",
    "ghp_abcdefghijklmnopqrstuvwxyz0123456789",
    "github_pat_11ABCDEFG0abcdefghijkl_mnopqrstuv",
    "AKIAIOSFODNN7EXAMPLE",
    "xoxb-123456789012-abcdefghijkl",
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N",
    "Bearer abcdef0123456789abcdef",
    "-----BEGIN RSA PRIVATE KEY-----\nMIIEpAIBAAKCAQEA\n-----END RSA PRIVATE KEY-----",
    "password=hunter2secreto",
    '{"api_key": "valor muy privado"}',
    "DB_PASSWORD: 'tr0ub4dor'",
    '{\\"client_secret\\": \\"anidado\\"}',
    "Authorization: Basic dXNlcjpwYXNz",
]
LEAKS = [
    "abcdefghijklmnop1234", "abcdefghijklmnopqrstuvwxyz0123456789", "11ABCDEFG0", "IOSFODNN7",
    "123456789012", "dozjgNryP4J3", "abcdef0123456789abcdef", "MIIEpAIBAAKCAQEA", "hunter2",
    "valor muy privado", "tr0ub4dor", "anidado", "dXNlcjpwYXNz", "valor-de-entorno-123",
]  # fmt: skip


def test_scrub_hides_every_pattern_and_keeps_json_valid(monkeypatch):
    monkeypatch.setenv("EURUS_FAKE_API_KEY", "valor-de-entorno-123")
    said = "Mira: " + " | ".join(SECRETS) + " y valor-de-entorno-123."
    clean = dataset.scrub(said)
    assert not [leak for leak in LEAKS if leak in clean]
    assert clean.count(dataset.REDACTED) >= len(SECRETS)
    # A tool call's arguments are JSON inside a string: still JSON, numbers untouched.
    args = dataset.scrub('{"token": "abc123", "max_tokens": 20, "token": 7, "q": "hola"}')
    assert json.loads(args) == {"token": 7, "max_tokens": 20, "q": "hola"}
    assert dataset.scrub("la clave es corta y los tokens: 2000") == (
        "la clave es corta y los tokens: 2000"
    )

    # Through `record`: prompt, tools and messages, and every line is still JSON.
    call = llm.FunctionToolCall(
        name="get_time", arguments='{"password": "hunter2secreto"}', call_id="c1"
    )
    dataset.record(_ctx(said, system=f"Eres Eurus. {said}"), [get_time], said, [call])
    written = "".join(p.read_text() for p in dataset.DIR.rglob("*") if p.is_file())
    assert not [leak for leak in LEAKS if leak in written]
    (day,) = dataset.DIR.glob("*.jsonl")
    (example,) = dataset.load(day)
    assert json.loads(example["messages"][-1]["tool_calls"][0]["function"]["arguments"]) == {
        "password": dataset.REDACTED
    }


def _others(root):
    """What shares the folder and is not the record: it cites its own prompt."""
    (root / "synthetic").mkdir(parents=True)
    (root / "prompts").mkdir(exist_ok=True)
    (root / "prompts" / "feedfeedfeedfeed.txt").write_text("seed prompt")
    seed = json.dumps({"system": "feedfeedfeedfeed", "tools": "0000000000000000"}) + "\n"
    (root / "synthetic" / "2020-01-01.jsonl").write_text(seed)
    (root / "seed-logs-2020.jsonl").write_text(seed)
    (root / "notes.txt").write_text("mine")
    return ["synthetic/2020-01-01.jsonl", "seed-logs-2020.jsonl", "notes.txt"] + [
        "prompts/feedfeedfeedfeed.txt"
    ]


def _old_day(root, name="2020-01-01"):
    """Today's recorded line moved to an old day, with a prompt only it cites."""
    dataset.record(_ctx(system="Prompt viejo."), [get_time], "Hola.", [])
    (today,) = root.glob("*.jsonl")
    today.rename(root / f"{name}.jsonl")


def test_cleanup_by_days_spares_what_is_not_the_record():
    root = dataset.DIR
    _old_day(root)
    dataset.record(_ctx(), [get_time], "Son las 12.", [])
    others = _others(root)
    assert len(list((root / "prompts").iterdir())) == 3

    assert dataset.cleanup() == 0  # keep_days 0: nothing goes
    assert (root / "2020-01-01.jsonl").exists()

    dataset.configure({"keep_days": 30})
    assert dataset.cleanup() == 1
    assert [p.stem for p in root.glob("*.jsonl") if dataset._DAY.match(p.name)] == [
        date.today().isoformat()
    ]
    assert all((root / name).exists() for name in others)
    assert len(list((root / "prompts").iterdir())) == 2  # the old day's prompt went
    assert len(list((root / "tools").iterdir())) == 1  # still cited by today
    (example,) = dataset.load(next(root.glob(f"{date.today().isoformat()}.jsonl")))
    assert example["messages"][0]["content"] == "Eres Eurus."


def test_over_the_cap_stops_recording_and_deletes_nothing(monkeypatch):
    root = dataset.DIR
    dataset.record(_ctx(), [get_time], "Son las 12.", [])
    (day,) = root.glob("*.jsonl")
    before = day.read_text()
    monkeypatch.setattr(dataset, "_bytes", lambda: 2 * 1024 * 1024)
    dataset.configure({"max_mb": 1})
    warned = []
    monkeypatch.setattr(dataset.logger, "warning", lambda *a, **k: warned.append(a))
    dataset.record(_ctx(), [get_time], "Otra.", [])
    dataset.record(_ctx(), [get_time], "Y otra.", [])
    assert day.read_text() == before
    assert len(warned) == 1  # once, not per call


def test_clear_deletes_only_the_record():
    root = dataset.DIR
    _old_day(root)
    dataset.record(_ctx(), [get_time], "Son las 12.", [])
    others = _others(root)
    info = dataset.info()
    assert (info["enabled"], info["days"], info["first"]) == (True, 2, "2020-01-01")
    assert info["last"] == date.today().isoformat() and info["bytes"] > 0

    assert dataset.clear() == 2
    assert all((root / name).exists() for name in others)
    assert [p.name for p in (root / "prompts").iterdir()] == ["feedfeedfeedfeed.txt"]
    assert not list((root / "tools").iterdir())
    assert dataset.info() == {
        "enabled": True,
        "bytes": len("seed prompt"),
        "days": 0,
        "first": None,
        "last": None,
    }
