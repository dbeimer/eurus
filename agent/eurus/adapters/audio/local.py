"""Local audio bridge. Keep LiveKit's private console dependency isolated here.

LiveKit 1.8's console already handles echo cancellation, buffering and playback
acknowledgements. Reuse that implementation instead of writing a second engine.
Check this adapter when upgrading LiveKit; no worker or room is required.
"""

import asyncio
import math
import threading
import time

from livekit.agents import AgentSession


class AudioLevels:
    """Small thread-safe envelopes; audio callbacks never draw or retain PCM."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._values = {"input": (0.0, 0.0), "output": (0.0, 0.0)}

    def update(self, channel: str, db: float) -> None:
        # Map normal speech into a visible range without amplifying room silence.
        value = max(0.0, min(1.0, (db + 55.0) / 43.0)) if math.isfinite(db) else 0.0
        now = time.monotonic()
        with self._lock:
            previous, timestamp = self._values[channel]
            self._values[channel] = (
                max(value, previous * math.exp(-(now - timestamp) / 0.16)),
                now,
            )

    def snapshot(self) -> tuple[float, float]:
        now = time.monotonic()
        with self._lock:
            return tuple(
                value * math.exp(-max(0.0, now - timestamp) / 0.16)
                for value, timestamp in self._values.values()
            )

    def reset(self) -> None:
        with self._lock:
            self._values = {"input": (0.0, 0.0), "output": (0.0, 0.0)}


class LocalAudio:
    def __init__(self, session: AgentSession) -> None:
        try:
            from livekit.agents.cli._legacy import AgentsConsole
        except ImportError as exc:
            raise RuntimeError(
                "Audio local incompatible con este SDK. Usa `eurus console` "
                "o revisa el adaptador adapters/audio/local.py."
            ) from exc

        self.levels = AudioLevels()
        levels = self.levels

        class MeteredConsole(AgentsConsole):
            def _sd_input_callback(self, indata, frame_count, timing, *status):
                super()._sd_input_callback(indata, frame_count, timing, *status)
                # LiveKit measures this after echo cancellation and gain control.
                levels.update("input", float(getattr(self, "_micro_db", -120.0)))

            def _sd_output_callback(self, outdata, frames, timing, *status):
                super()._sd_output_callback(outdata, frames, timing, *status)
                # Measure actual playback, including silence after interruptions.
                samples = outdata.astype("float32") / 32768.0
                rms = math.sqrt(float((samples * samples).mean())) if samples.size else 0.0
                levels.update("output", 20.0 * math.log10(max(rms, 1e-6)))

        self._console = MeteredConsole()
        self._console.acquire_io(loop=asyncio.get_running_loop(), session=session)
        self.muted = False
        self.suspended = False
        self._devices: tuple[str | None, str | None] = (None, None)

    def start(self, input_device: str | None, output_device: str | None) -> None:
        self._devices = (input_device, output_device)
        try:
            self._console.set_speaker_enabled(True, device=output_device)
            self._console.set_microphone_enabled(True, device=input_device)
            self._console.io_session.input.set_audio_enabled(not self.muted)
        except Exception:
            self.close()
            raise

    def toggle_mute(self) -> bool:
        self.muted = not self.muted
        self._console.io_session.input.set_audio_enabled(not self.muted and not self.suspended)
        return self.muted

    def suspend(self) -> None:
        """Gate both directions before stopping devices; keep the mute preference."""
        self.suspended = True
        session = self._console.io_session
        session.input.set_audio_enabled(False)
        session.output.set_audio_enabled(False)
        try:
            self._console.set_microphone_enabled(False)
        finally:
            self._console.set_speaker_enabled(False)
            self._console._io_audio_output.clear_buffer()
            channel = self._console._io_audio_input._audio_ch
            while not channel.empty():
                channel.recv_nowait()
            self.levels.reset()

    def resume(self) -> None:
        if not self.suspended:
            return
        try:
            self.start(*self._devices)
            self._console.io_session.output.set_audio_enabled(True)
            self._console.io_session.input.set_audio_enabled(not self.muted)
            self.suspended = False
        except Exception:
            self.suspend()
            raise

    def close(self) -> None:
        try:
            self._console.set_microphone_enabled(False)
        finally:
            self._console.set_speaker_enabled(False)


class DeferredLocalAudio:
    """Retain device preferences without acquiring a bridge in initial text mode."""

    def __init__(self, session, factory=LocalAudio):
        self.session, self.factory = session, factory
        self.levels = AudioLevels()
        self.bridge = None
        self.devices = (None, None)
        self.muted = False

    def start(self, input_device, output_device):
        self.devices = (input_device, output_device)

    def resume(self):
        if self.bridge is None:
            bridge = self.factory(self.session)
            try:
                bridge.start(*self.devices)
                if self.muted:
                    bridge.toggle_mute()
            except BaseException:
                bridge.close()
                raise
            self.bridge = bridge
            self.levels = bridge.levels
        else:
            self.bridge.resume()

    def suspend(self):
        if self.bridge is not None:
            self.bridge.suspend()

    def toggle_mute(self):
        self.muted = self.bridge.toggle_mute() if self.bridge else not self.muted
        return self.muted

    def close(self):
        if self.bridge is not None:
            self.bridge.close()
            self.bridge = None
