from eurus.adapters.observability import tracing


def test_tracing_is_off_without_endpoint(monkeypatch):
    monkeypatch.delenv("EURUS_OTEL_ENDPOINT", raising=False)
    monkeypatch.setattr(tracing, "_provider", None)
    assert not tracing.setup("room")
    tracing.flush()  # nothing installed: no-op


def test_tracing_installs_one_provider_per_process(monkeypatch):
    calls = []
    monkeypatch.setenv("EURUS_OTEL_ENDPOINT", "http://127.0.0.1:1/v1/traces")
    monkeypatch.setattr(tracing, "_provider", None)
    monkeypatch.setattr(
        "livekit.agents.telemetry.set_tracer_provider",
        lambda provider, metadata=None: calls.append((provider, metadata)),
    )
    assert tracing.setup("voice_room_1") and tracing.setup("voice_room_1")
    assert len(calls) == 1 and calls[0][1] == {"session.id": "voice_room_1"}
    assert calls[0][0].resource.attributes["openinference.project.name"] == "eurus"
    monkeypatch.setattr(tracing, "_provider", None)
