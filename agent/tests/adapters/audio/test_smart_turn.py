import numpy as np
import pytest

from eurus.adapters.audio import smart_turn


def test_features_pad_short_audio_in_front_and_keep_the_last_8_seconds():
    short = smart_turn.features(np.full(16000, 1000, np.int16))
    assert short.shape == (1, 80, 800) and short.dtype == np.float32
    tone = (np.sin(np.arange(12 * 16000) / 5) * 8000).astype(np.int16)
    np.testing.assert_allclose(smart_turn.features(tone), smart_turn.features(tone[-128000:]))


@pytest.mark.skipif(not smart_turn.PATH.exists(), reason="Smart Turn model not downloaded")
@pytest.mark.asyncio
async def test_detector_streams_through_the_smart_turn_model():
    detector = smart_turn.SmartTurnDetector()
    assert detector.model == "smart-turn-v3.2"
    assert 0.0 <= detector._smart.predict(np.zeros(8000, np.int16)) <= 1.0
    stream = detector.stream()
    assert stream._transport._eot is detector._smart
    assert stream._transport._buf._buffer_size == smart_turn.WINDOW
    await stream.aclose()
