"""Phonon on the Mac GPU with mlx-audio, behind the same engine interface PhononTTS uses
with ptts (`sample_rate`, `languages`, `voices`, `add_voice`, `stream`).

Same checkpoints and voice files as ptts; mlx-audio runs them with MLX instead of the CPU.
Installed only with `uv sync --group mlx-tts` (Apple Silicon). See docs/phonon-tts.md.
"""

from contextlib import contextmanager

import numpy as np

DEFAULT_INTERVAL = 0.08  # seconds of audio per chunk; Phonon decodes 80 ms frames


class MlxPhononEngine:
    def __init__(self, source: str, languages: set[str], streaming_interval=DEFAULT_INTERVAL):
        from mlx_audio.tts.utils import load

        self._model = load(source.removeprefix("hf://"))
        self.sample_rate = int(self._model.sample_rate)
        # mlx-audio picks no language: a language-specific checkpoint speaks only its own.
        self.languages = sorted(languages)
        self.streaming_interval = streaming_interval
        self._voices: dict[str, str | None] = {"default": None}

    @property
    def voices(self) -> list[str]:
        return list(self._voices)

    def add_voice(self, name: str, path: str) -> None:
        """A Gradium `.safetensors` embedding (`speaker_wavs`), as ptts takes it."""
        self._voices[name] = path

    @contextmanager
    def stream(self, text: str, *, voice: str | None = None):
        results = self._model.generate(
            text,
            voice=self._voices.get(voice) if voice else None,
            stream=True,
            streaming_interval=self.streaming_interval,
        )
        try:
            yield (
                np.asarray(result.audio, dtype=np.float32)
                for result in results
                if result.audio.size
            )
        finally:
            # Closing the generator stops decoding at the next frame (cancel, barge-in).
            close = getattr(results, "close", None)
            if callable(close):
                close()
