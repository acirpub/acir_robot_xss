"""Turn toward the speaker of a timed ASR utterance. Never open a PCM stream."""
from collections import deque
from dataclasses import dataclass
import logging
import math
import threading
import time

try:
    from ....capabilities.motion import JointTarget
    from ....capabilities._support import DeviceLock
except ImportError:
    from capabilities.motion import JointTarget
    from capabilities._support import DeviceLock

from ...perception.audition.respeaker import ReSpeaker
from .direction import SoundTurnConfig, absolute_yaw, direction, normalize

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SoundTurnStatus:
    state: str
    enabled: bool
    paused: bool
    last_error: str
    last_doa_deg: float | None
    target_deg: float | None
    valid_samples: int
    last_decision: str


class SoundTurn:
    def __init__(self, speech, motion, config=None, *, reader_factory=ReSpeaker,
                 clock=time.monotonic):
        self.speech, self.motion = speech, motion
        self.config = config or SoundTurnConfig.from_yaml()
        self._reader_factory, self._clock = reader_factory, clock
        self._guard = threading.RLock()
        self._owner = DeviceLock("doa:2886:0018")
        self._stop = threading.Event()
        self._reader = self._thread = self._subscription = None
        self._enabled = self._paused = False
        self._error = self._decision = ""
        self._samples = deque(maxlen=2000)
        self._recent = deque(maxlen=32)
        self._last_turn = -math.inf
        self._until = self._count = 0
        self._doa = self._target = None

    def _yaw(self):
        for joint in self.motion.get_status():
            if (joint.name == "head_yaw" and joint.position_valid and joint.state != "ERROR"
                    and math.isfinite(joint.position) and -.05 <= time.time() - joint.timestamp <= .5):
                return math.degrees(joint.position)
        return None

    def start(self):
        if self._enabled:
            return
        if self._thread is not None:
            raise RuntimeError("Close the previous sound_turn session first")
        self._limit = next((j for j in self.motion.get_capabilities() if j.name == "head_yaw"), None)
        if self._limit is None or self._yaw() is None:
            raise RuntimeError("sound_turn requires fresh head_yaw feedback")
        self._owner.acquire()
        try:
            self._reader = self._reader_factory()
            self._reader.read()
            self._stop.clear()
            self._samples.clear()
            self._recent.clear()
            self._last_turn, self._until = -math.inf, 0.
            self._doa = self._target = None
            self._count = 0
            self._error = self._decision = ""
            self._paused, self._enabled = False, True
            self._subscription = self.speech.subscribe_asr(self._on_asr)
            self._thread = threading.Thread(target=self._poll, name="sound-turn-doa", daemon=True)
            self._thread.start()
        except Exception:
            self.close()
            raise

    def configure(self, config):
        with self._guard:
            self.config = config
            self._samples.clear()

    def _sample(self):
        config = self.config
        # Software VAD gates samples. Probe hardware VAD without a second veto.
        angle, _ = self._reader.read()
        stamp = self._clock()
        listening = self.speech.get_status()["speak_state"] == "IDLE"
        yaw = self._yaw() if config.mount == "head" else 0.
        with self._guard:
            self._doa = angle
            if config is self.config and self._enabled and not self._paused and listening and yaw is not None:
                self._samples.append((stamp, absolute_yaw(self.config, angle, yaw)))

    def _poll(self):
        failures = 0
        while not self._stop.wait(1. / self.config.sample_hz):
            try:
                if self._paused:
                    continue
                self._sample()
                failures = 0
            except Exception as exc:
                failures += 1
                if failures >= 3:
                    with self._guard:
                        self._enabled = False
                        self._samples.clear()
                        self._error = str(exc)
                    log.error("sound_turn sampling stopped: %s", exc)
                    self._release_reader()
                    return

    def _on_asr(self, result):
        with self._guard:
            if not self._enabled or self._paused:
                return
            text = normalize(result.text)
            if not text or (self.config.trigger == "greeting" and text not in self.config.phrases):
                return
            if not result.utterance_id or result.utterance_id in self._recent:
                return
            self._recent.append(result.utterance_id)
            self._count, self._target = 0, None
            self._error = ""
            try:
                self._decision = self._turn(result.speech_intervals, self._clock())
            except Exception as exc:
                self._decision, self._error = "rejected", str(exc)
                log.warning("sound_turn rejected: %s", exc)

    def _turn(self, intervals, now):
        c = self.config
        if not intervals or not all(math.isfinite(a) and math.isfinite(b) and a < b <= now
                                    for a, b in intervals):
            return "invalid_timing"
        if any(b > start for (_, b), (start, _) in zip(intervals, intervals[1:])):
            return "invalid_timing"
        if now - intervals[-1][1] > c.max_age_seconds:
            return "expired"
        if now - self._last_turn < c.cooldown_seconds or now < self._until:
            return "cooldown"
        if getattr(self.motion, "manual_override", False):
            return "manual_override"
        samples = [(t, a) for t, a in self._samples if any(lo <= t <= hi for lo, hi in intervals)]
        self._count = len(samples)
        target = direction(samples, c.max_spread_deg)
        if target is None:
            return "insufficient_samples" if len(samples) < 3 else "unstable_direction"
        if abs(target) > c.max_target_deg:
            return "outside_sector"
        yaw = self._yaw()
        if yaw is None:
            return "stale_yaw"
        joint = self._limit
        position = min(joint.max_position, max(joint.min_position, math.radians(target)))
        self._target = math.degrees(position)
        distance = abs(self._target - yaw)
        if distance <= c.dead_zone_deg:
            return "dead_zone"
        speed = min(joint.max_velocity, math.radians(c.speed_deg_s))
        command = JointTarget("head_yaw", position, speed)
        until = now + math.radians(distance) / speed + c.hold_seconds
        if hasattr(self.motion, "turn_to_sound"):
            self.motion.turn_to_sound(command, until)
        else:
            self.motion.set_positions([command])
        self._last_turn, self._until = now, until
        log.info("sound_turn yaw %.1f -> %.1f deg, samples=%d", yaw, self._target, self._count)
        return "command_sent"

    def get_status(self):
        with self._guard:
            if not self._enabled:
                state = "ERROR" if self._error else "DISABLED"
            elif self._paused:
                state = "PAUSED"
            else:
                state = "TURNING" if self._clock() < self._until else "LISTENING"
            return SoundTurnStatus(state, self._enabled, self._paused, self._error,
                                   self._doa, self._target, self._count, self._decision)

    def pause(self):
        with self._guard:
            self._paused = True
            self._samples.clear()

    def resume(self):
        with self._guard:
            self._paused = False

    def disable(self):
        with self._guard:
            self._enabled = self._paused = False
            self._stop.set()
            self._samples.clear()

    def close(self):
        self.disable()
        if self._subscription:
            self._subscription.close()
            self._subscription = None
        if self._thread and self._thread.is_alive():
            self._thread.join()
        self._thread = None
        self._release_reader()

    def _release_reader(self):
        try:
            if self._reader is not None:
                self._reader.close()
        except Exception as exc:
            log.warning("ReSpeaker cleanup failed: %s", exc)
        finally:
            self._reader = None
            self._owner.release()

    stop = close
