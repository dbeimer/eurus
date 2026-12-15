import asyncio
from types import SimpleNamespace

import pytest

from eurus.adapters.audio.local import AudioLevels


def test_audio_envelopes_follow_speech_and_decay_without_new_frames(monkeypatch):
    now = [10.0]
    monkeypatch.setattr("eurus.adapters.audio.local.time.monotonic", lambda: now[0])
    levels = AudioLevels()
    levels.update("input", -20.0)
    mic, speaker = levels.snapshot()
    assert 0.7 < mic < 1.0
    assert speaker == 0.0
    now[0] += 1.0
    assert levels.snapshot()[0] < 0.01
    levels.update("output", 0.0)
    assert levels.snapshot()[1] == 1.0


def test_silence_and_invalid_levels_produce_zero_volume():
    levels = AudioLevels()
    levels.update("input", -120.0)
    levels.update("output", float("nan"))
    assert levels.snapshot() == (0.0, 0.0)


@pytest.mark.asyncio
async def test_playback_meter_reads_actual_output_and_decays_after_interruption():
    import numpy as np
    from livekit import rtc
    from livekit.agents import AgentSession

    from eurus.adapters.audio.local import LocalAudio

    session = AgentSession()
    audio = LocalAudio(session)
    bridge = audio._console
    timing = SimpleNamespace(outputBufferDacTime=0.0, currentTime=0.0)
    samples = np.full((2400, 1), 16000, dtype=np.int16)
    try:
        frame = rtc.AudioFrame(
            data=samples.tobytes(),
            sample_rate=24000,
            num_channels=1,
            samples_per_channel=2400,
        )
        await bridge._io_audio_output.capture_frame(frame)
        bridge._io_audio_output.flush()
        played = np.zeros_like(samples)
        bridge._sd_output_callback(played, 2400, timing)
        assert np.any(played != 0)
        assert audio.levels.snapshot()[1] > 0.9
        bridge._io_audio_output.clear_buffer()
        bridge._sd_output_callback(played, 2400, timing)
        assert np.all(played == 0)
        await asyncio.sleep(0.8)
        assert audio.levels.snapshot()[1] < 0.01
    finally:
        audio.close()
        await session.aclose()


@pytest.mark.asyncio
async def test_suspend_flushes_audio_and_restores_devices_and_mute(monkeypatch):
    from unittest.mock import Mock

    from livekit import rtc
    from livekit.agents import AgentSession

    from eurus.adapters.audio.local import LocalAudio

    session = AgentSession()
    audio = LocalAudio(session)
    bridge = audio._console
    monkeypatch.setattr(bridge, "set_microphone_enabled", Mock())
    monkeypatch.setattr(bridge, "set_speaker_enabled", Mock())
    audio.start("mic", "speaker")
    audio.toggle_mute()
    channel = bridge._io_audio_input._audio_ch
    channel.send_nowait(rtc.AudioFrame.create(24000, 1, 240))
    audio.levels.update("input", 0)
    try:
        audio.suspend()
        audio.suspend()
        assert channel.empty()
        assert not session.input.audio_enabled
        assert not session.output.audio_enabled
        assert audio.levels.snapshot() == (0, 0)
        audio.resume()
        assert not session.input.audio_enabled
        assert session.output.audio_enabled
        bridge.set_microphone_enabled.assert_called_with(True, device="mic")
        bridge.set_speaker_enabled.assert_called_with(True, device="speaker")
        audio.resume()
        audio.suspend()
        bridge.set_speaker_enabled.side_effect = lambda enable, **_: (
            (_ for _ in ()).throw(RuntimeError("device failed")) if enable else None
        )
        with pytest.raises(RuntimeError, match="device failed"):
            audio.resume()
        assert audio.suspended
        assert not session.input.audio_enabled
        assert not session.output.audio_enabled
    finally:
        audio.close()
        await session.aclose()
