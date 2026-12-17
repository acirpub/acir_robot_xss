from dataclasses import dataclass
import threading
import time

import numpy as np

from .._support import Capability, Events, config_path, config_values, positive
from ..types import CapabilityError, Code
from .types import AudioFrame


@dataclass(frozen=True)
class AudioConfig:
    input_device: int | str | None = None
    output_device: int | str | None = None
    sample_rate: int = 16000
    channels: int = 1
    channel_index: int = 0
    capture_enabled: bool = True

    def __post_init__(self):
        if type(self.capture_enabled) is not bool:
            raise ValueError("capture_enabled must be bool")
        if self.sample_rate < 8000 or self.channels < 1:
            raise ValueError("Invalid audio sample rate or channel count")
        if not 0 <= self.channel_index < self.channels:
            raise ValueError("channel_index must select a configured input channel")

    @classmethod
    def from_yaml(cls, path=None):
        _, data = config_values(path or config_path("audio"))
        return cls(**data)


class Audio(Capability):
    """Exclusive host audio owner and broadcast source of timestamped PCM."""

    def __init__(self, config=None, *, backend_factory=None):
        super().__init__()
        self.config = config or AudioConfig.from_yaml()
        self._backend_factory = backend_factory
        self._backend = None
        self._events = Events()
        self._sequence = 0
        self._last_audio = 0.0
        self._input_status = ""
        self._playing = False
        self._play_guard = threading.Lock()

    def start(self):
        with self._guard:
            if self.state == "READY":
                return
            self.state = "STARTING"
            try:
                from .devices import AudioDevices

                factory = self._backend_factory or AudioDevices
                self._backend = factory(self.config)
                if hasattr(self._backend, "reserve"):
                    self._backend.reserve()
                self._events = Events()
                if self.config.capture_enabled:
                    self._backend.open(self._on_audio)
                self.state = "READY"
            except Exception as exc:
                self.state, self.last_error = "ERROR", str(exc)
                if self._backend is not None:
                    self._backend.close()
                self._backend = None
                raise

    def _on_audio(self, data, status=""):
        samples = np.asarray(data, dtype=np.float32)
        if samples.ndim not in (1, 2) or not np.isfinite(samples).all():
            self._input_status = "Invalid audio block"
            return
        if samples.ndim == 1:
            channels = 1
        else:
            channels = samples.shape[1]
        self._sequence += 1
        now = time.monotonic()
        self._last_audio = now
        if status:
            self._input_status = str(status)
        samples = samples.copy()
        samples.setflags(write=False)
        self._events.publish(AudioFrame(
            self._sequence, time.time(), now, samples,
            self.config.sample_rate, channels, str(status or ""),
        ))

    def subscribe_capture(self, callback, capacity=100):
        if not self.config.capture_enabled:
            raise CapabilityError(Code.UNSUPPORTED, "Audio capture is disabled")
        with self._guard:
            self._require_ready()
        return self._events.subscribe(callback, capacity)

    def play(self, samples, sample_rate, speed=1.0, interrupted=lambda: False):
        """Play PCM synchronously. Return the first buffer monotonic time when available."""
        positive(sample_rate, "sample_rate")
        speed = positive(speed, "speed")
        with self._guard:
            self._require_ready()
        if not self._play_guard.acquire(blocking=False):
            raise CapabilityError(Code.BUSY, "Audio playback already active")
        self._playing = True
        try:
            return self._backend.play(samples, sample_rate, speed, interrupted)
        finally:
            self._playing = False
            self._play_guard.release()

    def get_status(self):
        return {
            "lifecycle": self.state,
            "capture_state": "CAPTURING" if self.state == "READY" and self.config.capture_enabled else "DISABLED",
            "playback_state": "PLAYING" if self._playing else "IDLE",
            "last_audio_age": time.monotonic() - self._last_audio if self._last_audio else None,
            "input_status": self._input_status,
            "last_error": self.last_error,
        }

    def get_capabilities(self):
        return {
            "capture": self.config.capture_enabled,
            "playback": True,
            "sample_rate": self.config.sample_rate,
            "channels": self.config.channels,
            "channel_index": self.config.channel_index,
            "formats": ["float32_pcm"],
        }

    def close(self):
        with self._guard:
            if self.state == "STOPPED":
                return
            self.state = "STOPPING"
        if self._playing:
            raise CapabilityError(Code.BUSY, "Audio playback still active")
        self._events.close()
        if self._backend is not None:
            self._backend.close()
        self._backend = None
        self.state = "STOPPED"

    stop = close
