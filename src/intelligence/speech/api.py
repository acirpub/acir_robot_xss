from dataclasses import dataclass
import logging
import queue
import threading
import time
import uuid

import numpy as np

try:  # Installed package: acir_robot_xss.intelligence.speech
    from ...capabilities._support import Capability, Events, Task, config_path, config_values, positive, relative_path
    from ...capabilities.audio import Audio
    from ...capabilities.types import CapabilityError, Code, Result
except ImportError:  # Source-tree tests
    from capabilities._support import Capability, Events, Task, config_path, config_values, positive, relative_path
    from capabilities.audio import Audio
    from capabilities.types import CapabilityError, Code, Result
from .text_normalizer import segments
from .types import AsrResult
from .vad.segmenter import Segmenter, voiced_intervals

log = logging.getLogger(__name__)


class SpeechTask(Task):
    """First audio chunk timestamps in the host monotonic clock, in seconds."""
    synthesis_started: float | None = None
    pcm_ready: float | None = None
    first_buffer: float | None = None


@dataclass(frozen=True)
class SpeechConfig:
    asr_config: str
    vad_config: str
    tts_config: str
    check_interval: float = .5
    window_seconds: float = 1
    pre_speech_seconds: float = .25
    silence_seconds: float = 1
    min_speech_seconds: float = .3
    max_speech_seconds: float = 30
    voice: str = "zf_001"
    voices: tuple[str, ...] = ("zf_001",)
    max_speak_seconds: float = 120
    enable_asr: bool = True
    enable_tts: bool = True

    def __post_init__(self):
        if type(self.enable_asr) is not bool or type(self.enable_tts) is not bool:
            raise ValueError("enable_asr and enable_tts must be bool")
        if isinstance(self.voices, str):
            raise ValueError("voices must be a sequence, not a string")
        voices = tuple(self.voices)
        if not voices or any(not isinstance(item, str) or not item.strip() for item in voices):
            raise ValueError("voices must contain nonempty voice identifiers")
        if len(set(voices)) != len(voices) or self.voice not in voices:
            raise ValueError("voices must be unique and include the default voice")
        object.__setattr__(self, "voices", voices)
        for name in (
            "check_interval", "window_seconds", "silence_seconds",
            "min_speech_seconds", "max_speech_seconds", "max_speak_seconds",
        ):
            positive(getattr(self, name), name)
        positive(self.pre_speech_seconds, "pre_speech_seconds", allow_zero=True)
        if self.check_interval > self.window_seconds or self.min_speech_seconds > self.max_speech_seconds:
            raise ValueError("Invalid VAD timing")

    @classmethod
    def from_yaml(cls, path=None):
        base, data = config_values(path or config_path("speech"))
        for key in ("asr_config", "vad_config", "tts_config"):
            data[key] = str(relative_path(base, data[key]))
        if "voices" in data:
            if not isinstance(data["voices"], list):
                raise ValueError("voices must be a YAML list")
            data["voices"] = tuple(data["voices"])
        return cls(**data)


class Speech(Capability):
    """VAD, ASR and TTS algorithms composed over one shared Audio owner."""

    def __init__(self, audio, config=None, *, asr_factory=None, vad_factory=None, tts_factory=None):
        super().__init__()
        if not isinstance(audio, Audio) and not all(
            hasattr(audio, name) for name in ("start", "subscribe_capture", "play", "close")
        ):
            raise TypeError("Speech requires an Audio-compatible capability")
        self.audio = audio
        self.config = config or SpeechConfig.from_yaml()
        self._factories = (asr_factory, vad_factory, tts_factory)
        self._asr = self._vad = self._tts = None
        self._audio_subscription = None
        self._owns_audio = False
        self._events = Events()
        self._queue = queue.Queue(100)
        self._stop = threading.Event()
        self._thread = None
        self._enabled = True
        self._epoch = 0
        self._speaking = False
        self._recognizing = False
        self._voice_active = False
        self._last_activity = self._last_vad = 0.
        self._task = None
        self._last_audio = 0.0
        self._dropped = 0
        self._input_status = ""
        self._delivery_guard = threading.RLock()

    def start(self):
        with self._guard:
            if self.state == "READY":
                return
            if self._thread and self._thread.is_alive() or self._task and not self._task.done:
                raise CapabilityError(Code.BUSY, "Previous speech work still active")
            self.state = "STARTING"
            try:
                if self.audio.state != "READY":
                    self.audio.start()
                    self._owns_audio = True
                if self.config.enable_asr and not self.audio.config.capture_enabled:
                    raise CapabilityError(Code.UNSUPPORTED, "ASR requires Audio capture")
                from .asr.paraformer import Paraformer
                from .vad.detector import Silero
                from .tts.easy_tts import EasyTTS

                tts_factory = lambda path: EasyTTS(
                    path, voice=self.config.voice, voices=self.config.voices
                )
                factories = tuple(a or b for a, b in zip(
                    self._factories, (Paraformer, Silero, tts_factory)
                ))
                self._asr = factories[0](self.config.asr_config) if self.config.enable_asr else None
                self._vad = factories[1](self.config.vad_config) if self.config.enable_asr else None
                self._tts = factories[2](self.config.tts_config) if self.config.enable_tts else None
                backend_voices = tuple(getattr(self._tts, "voices", ())) if self._tts is not None else ()
                if backend_voices and set(backend_voices) != set(self.config.voices):
                    raise ValueError(
                        "Speech configuration and TTS backend expose different voices: "
                        f"{self.config.voices!r} != {backend_voices!r}"
                    )
                self._events = Events()
                self._stop.clear()
                self._flush()
                self.state = "READY"
                if self.config.enable_asr:
                    self._audio_subscription = self.audio.subscribe_capture(self._on_audio, 100)
                    self._thread = threading.Thread(
                        target=self._listen, daemon=True, name="speech-asr"
                    )
                    self._thread.start()
            except Exception as exc:
                self.state, self.last_error = "ERROR", str(exc)
                if self._audio_subscription is not None:
                    self._audio_subscription.close()
                    self._audio_subscription = None
                for backend in (self._tts, self._vad, self._asr):
                    if backend is not None:
                        backend.close()
                self._tts = self._vad = self._asr = None
                if self._owns_audio:
                    self.audio.close()
                    self._owns_audio = False
                raise

    def warmup_tts(self):
        """Prime a resident synthesizer once before serving clients, without playing audio."""
        with self._guard:
            self._require_ready()
            if self._tts is None:
                return None
            if self._task and not self._task.done:
                raise CapabilityError(Code.BUSY, "Speech playback already active")
            started = time.monotonic()
            self._tts.synthesize("您好，欢迎您的到来！", self.config.voice)
            return time.monotonic() - started

    def _flush(self):
        self._epoch += 1
        self._voice_active = False
        self._last_activity = time.monotonic()
        self._last_vad = 0.
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break

    def _on_audio(self, frame):
        self._last_audio = frame.monotonic_time
        if frame.status:
            self._input_status = frame.status
        if self.state != "READY" or not self._enabled or self._speaking:
            return
        mono = np.asarray(frame.samples, dtype=np.float32)
        if mono.ndim == 2:
            mono = mono[:, self.audio.config.channel_index]
        if mono.ndim != 1 or not np.isfinite(mono).all():
            self._input_status = "Invalid audio block"
            return
        try:
            self._queue.put_nowait((self._epoch, mono.copy(), frame.monotonic_time,
                                    frame.sequence, bool(frame.status)))
        except queue.Full:
            self._dropped += 1
            self._flush()

    def _listen(self):
        c = self.config
        sample_rate = self.audio.config.sample_rate
        segmenter = Segmenter(sample_rate, c.pre_speech_seconds, c.silence_seconds,
                              c.min_speech_seconds, c.max_speech_seconds)
        window = np.empty(0, dtype=np.float32)
        pending = np.empty(0, dtype=np.float32)
        epoch = -1
        hop = int(c.check_interval * sample_rate)
        window_size = int(c.window_seconds * sample_rate)
        previous = None
        spans = []
        valid_after = 0.
        try:
            while not self._stop.is_set():
                try:
                    block_epoch, block, captured, sequence, fault = self._queue.get(timeout=.1)
                except queue.Empty:
                    continue
                if block_epoch != self._epoch:
                    continue
                if epoch != block_epoch:
                    epoch = block_epoch
                    segmenter.reset()
                    self._vad.reset()
                    window = np.empty(0, dtype=np.float32)
                    pending = window.copy()
                    spans.clear()
                    previous = None
                    valid_after = 0.
                # A discontinuity invalidates direction matching, not ASR itself.
                if fault or (previous and (sequence != previous[0] + 1 or
                        abs(captured - previous[1] - block.size / sample_rate) > .2)):
                    valid_after = captured
                previous = sequence, captured
                pending = np.concatenate((pending, block))
                while pending.size >= hop:
                    chunk, pending = pending[:hop], pending[hop:]
                    window = np.concatenate((window, chunk))[-window_size:]
                    speech = self._vad.speech(window, sample_rate)
                    end = captured - pending.size / sample_rate
                    if speech:
                        origin = end - window.size / sample_rate
                        spans.extend((origin + a / sample_rate, origin + b / sample_rate)
                                     for a, b in getattr(self._vad, "spans", [(0, window.size)]))
                    audio = segmenter.feed(chunk, speech)
                    with self._guard:
                        if epoch != self._epoch or self._speaking or not self._enabled:
                            break
                        self._last_vad = end
                        self._voice_active = bool(speech or segmenter.total)
                        if self._voice_active or audio is not None:
                            self._last_activity = time.monotonic()
                    if not segmenter.total:
                        intervals = voiced_intervals(spans, end, audio, sample_rate, valid_after)
                        spans.clear()
                    if audio is None:
                        continue
                    with self._guard:
                        if epoch != self._epoch or not self._enabled or self._speaking:
                            break
                        self._recognizing = True
                    try:
                        text = str(self._asr.recognize(audio)).strip()
                        with self._guard:
                            if text and epoch == self._epoch and self._enabled and not self._speaking:
                                self._events.publish((
                                    epoch, AsrResult(uuid.uuid4().hex, text, time.time(), intervals)
                                ))
                    finally:
                        with self._guard:
                            self._recognizing = False
                            self._last_activity = time.monotonic()
        except Exception as exc:
            self.last_error, self.state = str(exc), "ERROR"
            log.exception("Speech ASR worker failed")

    def subscribe_asr(self, callback):
        if not self.config.enable_asr:
            raise CapabilityError(Code.UNSUPPORTED, "ASR is disabled in this Speech instance")

        def deliver(item):
            epoch, result = item
            with self._delivery_guard:
                with self._guard:
                    if epoch != self._epoch or not self._enabled or self._speaking:
                        return
                callback(result)

        return self._events.subscribe(deliver, 50)

    def set_asr_enabled(self, enabled):
        if type(enabled) is not bool:
            raise CapabilityError(Code.INVALID_ARGUMENT, "enabled must be bool")
        if not self.config.enable_asr:
            raise CapabilityError(Code.UNSUPPORTED, "ASR is disabled in this Speech instance")
        with self._delivery_guard:
            with self._guard:
                self._require_ready()
                self._enabled = enabled
                self._flush()
        return Result()

    def _quiet_seconds(self):
        now = time.monotonic()
        if (not self._enabled or self._speaking or self._recognizing or self._voice_active
                or not self._last_vad or now - self._last_vad > max(1., 2 * self.config.check_interval)):
            return -1.
        return max(0., now - self._last_activity)

    def speak(self, text, voice="", speed=1, *, quiet_seconds=None):
        if not isinstance(text, str) or not text.strip():
            raise CapabilityError(Code.INVALID_ARGUMENT, "Nonempty text required")
        speed = positive(speed, "speed")
        if not .5 <= speed <= 2 or len(text) > 2000:
            raise CapabilityError(Code.OUT_OF_RANGE, "Speed must be .5..2 and text <=2000 chars")
        voice = voice or self.config.voice
        if voice not in self.config.voices:
            raise CapabilityError(Code.UNSUPPORTED, f"Unsupported voice: {voice}")
        with self._guard:
            self._require_ready()
            if self._tts is None:
                raise CapabilityError(Code.UNSUPPORTED, "TTS is disabled in this deployment")
            if self._task and not self._task.done:
                raise CapabilityError(Code.BUSY, "Speech playback already active")
            if quiet_seconds is not None:
                quiet_seconds = positive(quiet_seconds, "quiet_seconds", allow_zero=True)
                if self._quiet_seconds() < quiet_seconds:
                    raise CapabilityError(Code.BUSY, "No quiet listening window for greeting")
            task = self._task = SpeechTask()
            self._speaking = True
            self._flush()
            deadline = time.monotonic() + self.config.max_speak_seconds

        def run(task):
            def interrupted():
                return task.cancelled.is_set() or time.monotonic() >= deadline or self._stop.is_set()
            try:
                for index, part in enumerate(segments(text)):
                    if interrupted():
                        break
                    task.feedback = "SYNTHESIZING"
                    if index == 0:
                        task.synthesis_started = time.monotonic()
                    audio, rate = self._tts.synthesize(part, voice)
                    if index == 0:
                        task.pcm_ready = time.monotonic()
                    if interrupted():
                        break
                    task.feedback = "PLAYING"
                    first_buffer = self.audio.play(audio, rate, speed, interrupted)
                    if index == 0 and isinstance(first_buffer, float):
                        task.first_buffer = first_buffer
                if task.cancelled.is_set() or self._stop.is_set():
                    return Result(Code.CANCELLED, "Playback cancelled")
                if time.monotonic() >= deadline:
                    return Result(Code.TIMEOUT, "Playback deadline exceeded")
                return Result()
            finally:
                with self._guard:
                    self._speaking = False
                    self._flush()

        return task.launch(run)

    def get_status(self):
        with self._guard:
            asr_state = (
                "UNAVAILABLE" if not self.config.enable_asr else
                "DISABLED" if not self._enabled else
                "ERROR" if self.state != "READY" else
                "SUPPRESSED" if self._speaking else
                "RECOGNIZING" if self._recognizing else "LISTENING"
            )
            return {
                "asr_state": asr_state,
                "speech_active": self._voice_active,
                "quiet_seconds": self._quiet_seconds(),
                "speak_state": (self._task.feedback or "SYNTHESIZING") if self._speaking else "IDLE",
                "lifecycle": self.state,
                "last_error": self.last_error,
                "last_audio_age": time.monotonic() - self._last_audio if self._last_audio else None,
                "dropped_blocks": self._dropped,
                "input_status": self._input_status,
            }

    def get_capabilities(self):
        asr_languages = ["zh"] if self.config.enable_asr else []
        tts_languages = list(getattr(self._tts, "languages", ("zh",))) if self.config.enable_tts else []
        return {
            "languages": list(dict.fromkeys(asr_languages + tts_languages)),
            "asr_languages": asr_languages,
            "tts_languages": tts_languages,
            "voices": list(self.config.voices) if self.config.enable_tts else [],
            "default_voice": self.config.voice,
            "min_speed": .5,
            "max_speed": 2.0,
            "asr_backend": "paraformer" if self.config.enable_asr else None,
            "tts_backend": "easy_tts_server" if self.config.enable_tts else None,
            "streaming_asr": False,
        }

    def close(self):
        with self._guard:
            if self.state == "STOPPED":
                return
            self.state = "STOPPING"
            self._flush()
            self._stop.set()
            task = self._task
            if task and not task.done:
                task.cancel()
        if task and not task.done:
            task.wait(5)
        if self._audio_subscription is not None:
            self._audio_subscription.close()
            self._audio_subscription = None
        if self._thread:
            self._thread.join(5)
            if self._thread.is_alive():
                self.state = "ERROR"
                raise CapabilityError(Code.TIMEOUT, "ASR worker still running; audio resource retained")
            self._thread = None
        for backend in (self._tts, self._vad, self._asr):
            if backend is not None:
                backend.close()
        self._events.close()
        self._tts = self._vad = self._asr = None
        if self._owns_audio:
            self.audio.close()
            self._owns_audio = False
        self.state = "STOPPED"

    stop = close
