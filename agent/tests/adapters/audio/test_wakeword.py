import numpy as np
from livekit import rtc

from eurus.adapters.audio import wakeword
from eurus.adapters.audio.wakeword import BLOCK, WakeWordDetector


class FakeModel:
    def __init__(self, scores):
        self.scores = list(scores)
        self.blocks = []

    def predict(self, block):
        self.blocks.append(len(block))
        return {"eurus": self.scores.pop(0) if self.scores else 0.0}


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


def frame(samples=BLOCK, rate=16000, channels=1):
    data = np.zeros(samples * channels, dtype=np.int16).tobytes()
    return rtc.AudioFrame(data, rate, channels, samples)


def run(scores, frames):
    hits, clock = [], Clock()
    detector = WakeWordDetector(FakeModel(scores), 0.5, lambda: hits.append(clock.now), clock)
    for f in frames:
        detector.feed(f)
        clock.now += 0.08
    return detector, hits


def test_a_run_of_high_scores_is_one_detection():
    _, hits = run([0.9, 0.95, 0.9, 0.8, 0.1], [frame()] * 5)
    assert len(hits) == 1


def test_scores_below_threshold_never_detect():
    _, hits = run([0.49, 0.3, 0.2], [frame()] * 3)
    assert hits == []


def test_detects_again_after_the_suppression_second():
    scores = [0.9] + [0.0] * 13 + [0.9]
    _, hits = run(scores, [frame()] * 15)
    assert len(hits) == 2


def test_resamples_and_downmixes_into_1280_sample_blocks():
    detector, _ = run([], [frame(samples=480, rate=48000, channels=2)] * 20)  # 200 ms
    assert detector.model.blocks and set(detector.model.blocks) == {BLOCK}


def test_missing_model_returns_none_without_raising(tmp_path):
    options = {"enabled": True, "model_path": str(tmp_path / "nope.onnx"), "threshold": 0.5}
    assert wakeword.load(options, lambda: None) is None


def test_disabled_does_not_load(tmp_path):
    options = {"enabled": False, "model_path": str(tmp_path / "nope.onnx"), "threshold": 0.5}
    assert wakeword.load(options, lambda: None) is None
