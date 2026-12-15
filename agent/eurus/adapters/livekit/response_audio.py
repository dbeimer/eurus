"""Control audio generation, including OpenAI Realtime's server-side modality.

LiveKit 1.8 exposes output gating but not runtime Realtime modality updates.
Keep its private option/session access here; verify this adapter on SDK upgrades.
"""

from livekit.agents import AgentSession, llm
from livekit.plugins import openai


def set_response_audio(session: AgentSession, *, enabled: bool) -> None:
    if not enabled:
        session.output.set_audio_enabled(False)
    model = session.llm
    if isinstance(model, llm.RealtimeModel):
        if not isinstance(model, openai.realtime.RealtimeModel):
            raise RuntimeError("El modelo Realtime no permite cambiar la generación de audio")
        modalities = ["audio"] if enabled else ["text"]
        # Keep reconnects and future sessions consistent with the active modality.
        model._opts.modalities = modalities.copy()
        for stream in model._sessions:
            stream._opts.modalities = modalities.copy()
            stream.send_event(
                {
                    "type": "session.update",
                    "session": {"type": "realtime", "output_modalities": modalities.copy()},
                }
            )
    # In the pipeline SDK this skips tts_node entirely, rather than muting its output.
    if enabled:
        session.output.set_audio_enabled(True)
