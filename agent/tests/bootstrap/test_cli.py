from livekit import agents

from eurus import cli


def test_a_busy_cpu_never_turns_a_call_away(monkeypatch):
    started = []
    monkeypatch.setattr("sys.argv", ["eurus", "dev"])
    monkeypatch.setattr("eurus.config.settings.load_settings", lambda **_: None)
    monkeypatch.setattr(agents.cli, "run_app", started.append)

    cli.main()

    assert started[0].load_fnc() == 0
