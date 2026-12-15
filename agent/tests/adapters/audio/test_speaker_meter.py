import numpy as np
from livekit import rtc

from eurus.adapters.audio.speaker import END, RESET, SAMPLE_RATE, START, SpeakerMeter


class Check:
    """Scores a window by its amplitude: 0.1 → the owner (0.8), anything else another voice."""

    threshold = 0.5
    filter = True

    def score_samples(self, mono):
        return 0.8 if abs(mono.mean() - 0.1) < 0.01 else 0.2


def frames(seconds, value, rate=SAMPLE_RATE):
    samples = np.full(int(seconds * rate), int(value * 32767), dtype=np.int16)
    step = rate // 50  # 20 ms frames, as LiveKit sends them
    return [
        rtc.AudioFrame(samples[i : i + step].tobytes(), rate, 1, step)
        for i in range(0, len(samples), step)
    ]


def say(meter, seconds, value, rate=SAMPLE_RATE):
    meter.feed(START)
    for frame in frames(seconds, value, rate):
        meter.feed(frame)
    meter.feed(END)


def test_turn_mean_is_weighted_by_duration_and_taken_once():
    meter = SpeakerMeter(Check())
    say(meter, 3.0, 0.1)  # two owner windows
    say(meter, 1.0, 0.3)  # one shorter window of another voice (rest at END)
    assert abs(meter.take() - (0.8 * 3 + 0.2 * 1) / 4) < 0.02
    assert meter.take() is None  # taken: the next turn starts empty


def test_other_voice_is_dropped_only_with_the_filter_and_resets_clear_the_turn():
    meter = SpeakerMeter(Check())
    say(meter, 2.0, 0.3)
    assert not meter.owner_turn()
    say(meter, 2.0, 0.3)
    meter.check.filter = False
    assert meter.owner_turn()  # only logged while calibrating
    say(meter, 2.0, 0.3)
    meter.feed(RESET)  # interruption or cancellation
    assert meter.take() is None
    say(meter, 0.2, 0.3)  # too short to score: the turn is let through
    meter.check.filter = True
    assert meter.owner_turn()


def test_audio_outside_speech_is_only_preroll_and_other_rates_are_resampled():
    meter = SpeakerMeter(Check())
    for frame in frames(3.0, 0.3, rate=48000):  # nobody speaking: not scored
        meter.feed(frame)
    assert meter.take() is None
    for frame in frames(1.0, 0.1, rate=48000):  # the preroll: the phrase began before the VAD
        meter.feed(frame)
    say(meter, 2.0, 0.1, rate=48000)
    assert meter.take() > 0.7
