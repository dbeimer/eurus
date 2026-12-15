"""LiveKit's OpenTelemetry traces (user turns, LLM with prompt and reply, tools, STT, TTS) sent
to a local OTLP collector, Arize Phoenix (docs/observability.md). Only with EURUS_OTEL_ENDPOINT
set; without it nothing is installed. Traces carry the conversation: keep the collector local."""

import os

_provider = None  # one per process: every LiveKit job runs in its own


def setup(room: str | None = None) -> bool:
    """Install the exporter for this process; True if tracing is on."""
    global _provider
    endpoint = os.environ.get("EURUS_OTEL_ENDPOINT")
    if not endpoint:
        return False
    if _provider is None:
        from livekit.agents.telemetry import set_tracer_provider
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        # `openinference.project.name`: Phoenix files the traces under the "eurus" project.
        resource = Resource.create({"service.name": "eurus", "openinference.project.name": "eurus"})
        _provider = TracerProvider(resource=resource)
        _provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
        set_tracer_provider(_provider, metadata={"session.id": room} if room else None)
    return True


def flush() -> None:
    """Send what is buffered before the job process ends."""
    if _provider is not None:
        _provider.force_flush(5000)
