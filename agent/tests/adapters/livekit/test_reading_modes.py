"""Switching between voice and text mode while the reading tool reads, on a real session."""

import asyncio
from unittest.mock import Mock

import pytest
from livekit.agents import Agent, AgentSession
from livekit.agents.voice import io

from eurus.adapters.livekit.session import SessionRuntime
from eurus.application.state import ConversationState
from eurus.tools.reading_tool import Reader, Source

OPTS = {"max_file_mb": 5, "lead_seconds": 0.02, "resume_delay_seconds": 0.1, "auto_resume": True}
SENTENCES = 30


class AudioSink(io.AudioOutput):
    def __init__(self):
        capabilities = io.AudioOutputCapabilities(pause=False)
        super().__init__(label="sink", capabilities=capabilities, sample_rate=24000)
        self.duration = 0.0

    async def capture_frame(self, frame):
        await super().capture_frame(frame)
        self.duration += frame.duration

    def flush(self):
        super().flush()
        self.on_playback_finished(playback_position=self.duration, interrupted=False)

    def clear_buffer(self):
        pass


class TextSink(io.TextOutput):
    def __init__(self):
        super().__init__(label="text", next_in_chain=None)
        self.text = ""

    async def capture_text(self, text):
        self.text += text

    def flush(self):
        pass


class Speech:
    options = {"segment_chars": 120}

    def __init__(self):
        self.spoken = []

    async def read_audio(self, text):
        self.spoken.append(int(text.split()[1].rstrip(".")))
        yield b"\x01\x00" * 1920  # 80 ms per sentence


async def _until(condition, timeout=8):
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.01)


async def _runtime(mode, local_audio=False):
    session = AgentSession()
    audio, text = AudioSink(), TextSink()
    session.output.audio, session.output.transcription = audio, text
    state = ConversationState(interaction_mode=mode)
    runtime = SessionRuntime(session, state)
    if local_audio:  # the local console: a device that text mode suspends
        runtime.audio = runtime.interaction.audio = Mock(toggle_mute=Mock(return_value=False))
    speech = Speech()
    # Same rule as bootstrap/local.py.
    runtime.reader = reader = Reader(
        session,
        OPTS,
        can_play=lambda: runtime.audio is None or state.interaction_mode == "voice",
    )
    reader._tts = lambda: speech
    reader.told = []
    reader._tell = reader.told.append
    await runtime.start(Agent(instructions=""))
    return runtime, reader, speech, audio, text


async def _switch(runtime, target):
    assert runtime.interaction.set_mode(target)
    await runtime.interaction.task
    assert runtime.state.interaction_mode == target
    # Eurus's own replies: audible in voice mode, silent in text mode.
    assert runtime.session.output.audio_enabled == (target == "voice")


def _book():
    return "".join(f"Frase {n}. " for n in range(SENTENCES))


@pytest.mark.asyncio
@pytest.mark.parametrize("modes", [("voice", "text", "voice"), ("text", "voice", "text")])
async def test_reading_survives_mode_switches_without_skipping_or_leaking(modes):
    runtime, reader, speech, audio, text = await _runtime(modes[0])
    try:
        await reader.start(Source("libro.md", _book()))
        for target in modes[1:]:
            played = audio.duration
            await _until(lambda: audio.duration >= played + 0.24)  # three more sentences heard
            await _switch(runtime, target)
            # The switch interrupts; the reading resumes by itself in the new mode.
            await _until(lambda: reader.state == "reading" and audio.duration > played + 0.3)
            assert runtime.session.output.audio_enabled == (target == "voice")
        await _until(lambda: reader.state == "done")
        # Each resume repeats at most the interrupted sentences; nothing is skipped.
        steps = [b - a for a, b in zip(speech.spoken, speech.spoken[1:])]
        assert all(step <= 1 for step in steps), speech.spoken
        assert sum(step < 1 for step in steps) == 2  # one step back per switch
        assert speech.spoken[0] == 0 and speech.spoken[-1] == SENTENCES - 1
        assert len(reader.told) == 1  # the end is announced once, at the real end
        assert text.text == ""
        assert not [item for item in runtime.session.history.items if item.type == "message"]
        assert runtime.session.output.audio_enabled == (modes[-1] == "voice")
    finally:
        await runtime.aclose()


@pytest.mark.asyncio
async def test_console_switch_to_text_pauses_and_voice_needs_an_explicit_continue():
    runtime, reader, speech, audio, _ = await _runtime("voice", local_audio=True)
    try:
        await reader.start(Source("libro.md", _book()))
        await _until(lambda: len(speech.spoken) >= 3)
        await _switch(runtime, "text")  # the console closes its audio device
        await _until(lambda: reader.state == "paused")
        heard = len(speech.spoken)
        await asyncio.sleep(0.4)
        assert len(speech.spoken) == heard and not reader.told  # silent, and not "finished"
        assert reader.status().startswith('paused: "libro.md"')
        await _switch(runtime, "voice")
        await asyncio.sleep(0.4)
        assert reader.state == "paused" and len(speech.spoken) == heard
        await reader.continue_()
        await _until(lambda: reader.state == "done")
        assert speech.spoken[heard] <= speech.spoken[heard - 1]  # from the interrupted sentence
        assert speech.spoken[-1] == SENTENCES - 1 and len(reader.told) == 1
    finally:
        await runtime.aclose()


@pytest.mark.asyncio
async def test_paused_reading_stays_paused_across_mode_switches():
    runtime, reader, speech, _, _ = await _runtime("voice")
    try:
        await reader.start(Source("libro.md", _book()))
        await _until(lambda: len(speech.spoken) >= 3)
        await reader.pause()
        heard = len(speech.spoken)
        await _switch(runtime, "text")
        await _switch(runtime, "voice")
        await asyncio.sleep(0.4)
        assert reader.state == "paused" and len(speech.spoken) == heard
        await _switch(runtime, "text")
        await reader.continue_()  # resumes in text mode: it sounds, Eurus stays silent
        await _until(lambda: reader.state == "done")
        assert not runtime.session.output.audio_enabled and speech.spoken[-1] == SENTENCES - 1
    finally:
        await runtime.aclose()
