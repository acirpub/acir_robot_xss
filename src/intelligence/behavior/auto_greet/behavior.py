"""React to one visit on a private bounded subscriber, independently of head control."""
import logging
import random
import threading
import time

from .config import AutoGreetConfig
from .policy import VisitPolicy
from .status import AutoGreetStatus

log = logging.getLogger(__name__)


def _salutation_for(key):
    # Only resolve the selected ID when a greeting is actually due.
    from ...perception.vision.face_recognition import FaceRecognitionConfig, PersonStore
    try:
        settings = FaceRecognitionConfig.from_yaml()
        if settings.enabled:
            profile = PersonStore(settings).read(key)
            if profile.enabled:
                return profile.salutation
    except Exception as exc:
        log.warning("Cannot resolve greeting salutation: %s", exc)
    return ""


class AutoGreet:
    def __init__(self, perception, output, config=None, *, clock=time.monotonic, timing_log=None):
        self.perception, self.output = perception, output
        self.config = config or AutoGreetConfig.from_yaml()
        self._clock = clock
        self._timing_log = timing_log or log.info
        self._guard = threading.RLock()
        self._visit = VisitPolicy()
        self._subscription = self._cancel = self._target_id = None
        self._enabled = self._paused = False
        self._last = self._error = ""
        self._count = 0

    def start(self):
        with self._guard:
            if self._subscription is None:
                self._subscription = self.perception.subscribe(self._on_observation, capacity=1)
            self._enabled = True

    def configure(self, config):
        with self._guard:
            self.config = config

    def _on_observation(self, observation):
        # FacePerception and RosFacePerceptionSource each deliver on a dedicated
        # subscription thread. Slow output cannot stall the detector or face_follow.
        with self._guard:
            if not self._enabled or self._paused or self._cancel is not None:
                return
            c, now = self.config, self._clock()
            if not -.1 <= time.time() - observation.timestamp <= c.presence.max_observation_age_seconds:
                return
            self._target_id = observation.target.track_id if observation.target else None
            if not self._visit.observe(observation, now, c, self.output.block_reason(c), _salutation_for):
                return
            text = ""
            if c.speech.enabled:
                salutation = self._visit.salutation
                choices = (tuple(s.replace("{salutation}", salutation)
                                 for s in c.speech.known_greetings)
                           if salutation else c.speech.greetings)
                other = [s for s in choices if s != self._last]
                text = random.choice(other or choices) if c.speech.random else choices[0]
            v = self._visit
            dispatch = self._clock()
            identity_ms = ("na" if v.identified is None else f"{v.identified * 1000:.1f}")
            delay_ms = ("na" if v.identified is None else f"{(dispatch - v.identified) * 1000:.1f}")
            self._timing_log(
                f"[GREET_TIMING] first_target_ms={v.first_target * 1000:.1f} "
                f"area_ms={v.last_entry * 1000:.1f} identity_ms={identity_ms} "
                f"ready_ms={v.last_ready * 1000:.1f} dispatch_ms={dispatch * 1000:.1f} "
                f"area_to_dispatch_ms={(dispatch - v.last_entry) * 1000:.1f} "
                f"identity_to_dispatch_ms={delay_ms} personalized={bool(v.salutation)} "
                f"speech={c.speech.enabled}"
            )
            self._cancel = cancel = threading.Event()
            self._error = ""
        try:
            warning = self.output.greet(c, text, cancel)
            with self._guard:
                if not cancel.is_set():
                    self._count += 1
                    self._last = text
                    self._error = warning or ""
                    log.info("auto_greet completed, count=%d", self._count)
        except Exception as exc:
            with self._guard:
                if not cancel.is_set():
                    self._error = str(exc)
                    log.warning("auto_greet skipped: %s", exc)
        finally:
            with self._guard:
                self._cancel = None

    def get_status(self):
        with self._guard:
            now, v = self._clock(), self._visit
            stale = (v.last_seen_frame is None or
                     now - v.last_seen_frame > self.config.presence.max_observation_age_seconds)
            state = ("DISABLED" if not self._enabled else "PAUSED" if self._paused else
                     "GREETING" if self._cancel else "WAITING_DATA" if stale else v.state)
            return AutoGreetStatus(state, self._enabled, self._paused, self._error,
                                   None if stale else self._target_id, self._count,
                                   self._last, v.reason,
                                   max(0., self.config.policy.cooldown_seconds - (now - v.last_trigger)))

    def pause(self):
        with self._guard:
            self._paused = True
            self._visit.reset_evidence()
            if self._cancel:
                self._cancel.set()

    def resume(self):
        with self._guard:
            self._paused = False

    def disable(self):
        with self._guard:
            self.pause()
            self._enabled = self._paused = False

    def close(self):
        self.disable()
        if self._subscription is not None:
            self._subscription.close()
            self._subscription = None

    stop = close
