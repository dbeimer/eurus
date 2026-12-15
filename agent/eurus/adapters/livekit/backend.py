"""Translate the application conversation port into LiveKit operations."""

from eurus.adapters.livekit.context import reset_context
from eurus.adapters.livekit.response_audio import set_response_audio


class LiveKitBackend:
    def __init__(self, session, *, prepare_voice=None, cancel_calls=None):
        self.session = session
        self._prepare_voice = prepare_voice
        self._cancel_calls = cancel_calls

    def set_input_audio(self, enabled):
        self.session.input.set_audio_enabled(enabled)

    def set_output_audio(self, enabled):
        self.session.output.set_audio_enabled(enabled)

    def audio_policy(self, enabled):
        set_response_audio(self.session, enabled=enabled)

    def clear_user_turn(self):
        self.session.clear_user_turn()

    def generate_reply(self, **kwargs):
        return self.session.generate_reply(**kwargs)

    async def interrupt(self, *, force):
        if self._cancel_calls:
            await self._cancel_calls()
        await self.session.interrupt(force=force)

    async def reset(self):
        await reset_context(self.session)

    async def prepare_voice(self):
        resources = self.session.__dict__.get("_eurus_voice")
        if resources is not None:
            await resources.prepare()
        if self._prepare_voice:
            await self._prepare_voice()
