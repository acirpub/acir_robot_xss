"""Identify only the current target, with at most one frame waiting for inference."""
from dataclasses import replace
import logging
import threading
import time

try:
    from .....capabilities._support import Events
except ImportError:
    from capabilities._support import Events

from .model import Encoder
from .persons import PersonStore

log = logging.getLogger(__name__)


def match(feature, gallery, config):
    scores = sorted(((float(feature @ v), key) for key, v in gallery.items()), reverse=True)
    if not scores or scores[0][0] < config.similarity_threshold:
        return ""
    if len(scores) > 1 and scores[0][0] - scores[1][0] < config.min_margin:
        return ""
    return scores[0][1]


class FaceRecognizer:
    def __init__(self, config, detection, *, store=None, encoder=None):
        self.config, self.detection = config, detection
        self.store = store or PersonStore(config)
        self._encoder = encoder
        self._revision = None
        self._gallery = {}
        self._next_log = 0.
        self._lock = threading.Lock()
        self._active = False
        self._generation = 0
        self._track = None
        self._last_frame = self._submitted = float("-inf")
        self._reset()
        self._jobs = Events()
        self._jobs.subscribe(self._process, capacity=1)
        self._jobs.publish(None)

    def _reset(self):
        self._winner = ""
        self._hits = 0
        self._sample = float("-inf")

    def observe(self, frame, target):
        stamp = frame.monotonic_time
        eligible = (target is not None and target.confirmed and len(target.landmarks) == 5
                    and target.bbox[2] >= self.config.min_face_width)
        track = target.track_id if eligible else None
        with self._lock:
            if track != self._track or stamp - self._last_frame > .5:
                self._generation += 1
                self._track = track
                self._reset()
            self._last_frame = stamp
            active = self._active
            generation = self._generation
            known = (self._hits >= self.config.confirm_hits and
                     0 <= stamp - self._sample <= max(.5, 1.5 / self.config.max_recognition_hz))
            person_id = self._winner if known else ""
        # Even an initially empty gallery can be enrolled without restarting vision.
        interval = 1 / self.config.max_recognition_hz if eligible and active else .25
        if stamp - self._submitted >= interval:
            self._submitted = stamp
            self._jobs.publish((generation, stamp, frame.image, target.landmarks) if eligible else None)
        if target is None or not active:
            return target
        return replace(target, person_id=person_id, identity_pending=not person_id)

    def _reload(self):
        revision = self.store.revision()
        if revision == self._revision:
            return
        with self._lock:
            self._active = False
            self._reset()
        self._gallery = {}
        self._revision = revision
        if any(p.enabled for p in self.store.profiles()):
            if self._encoder is None:
                self._encoder = Encoder(self.config, self.detection)
            self._gallery = self.store.gallery(self._encoder)
        with self._lock:
            self._active = bool(self._gallery)
        log.info("Face identification gallery loaded, count=%d", len(self._gallery))

    def _process(self, job):
        try:
            self._reload()
            if not self._gallery or job is None:
                return
            generation, stamp, image, landmarks = job
            feature = self._encoder.encode(image, landmarks)
            key = match(feature, self._gallery, self.config)
            with self._lock:
                if generation != self._generation or self._last_frame - stamp > .5:
                    return
                if key != self._winner or stamp - self._sample > max(.7, 2 / self.config.max_recognition_hz):
                    self._reset()
                self._winner, self._sample = key, stamp
                self._hits += 1
        except Exception as exc:
            with self._lock:
                self._reset()
            now = time.monotonic()
            if now >= self._next_log:
                log.warning("Face identification unavailable, no name will be used: %s", exc)
                self._next_log = now + 30.

    def close(self):
        self._jobs.close()
