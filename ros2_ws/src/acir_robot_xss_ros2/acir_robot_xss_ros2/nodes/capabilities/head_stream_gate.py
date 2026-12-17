"""Give explicit head commands priority over background target streams."""
from contextlib import contextmanager
import threading
import time


class HeadStreamGate:
    def __init__(self, delay=3.0, clock=time.monotonic):
        self._clock = clock
        self._delay = delay
        self._lock = threading.RLock()
        self._active = 0
        self._until = 0.0

    @contextmanager
    def manual(self, uses_head):
        if not uses_head:
            yield
            return
        with self._lock:
            self._active += 1
        try:
            yield
        finally:
            with self._lock:
                self._active -= 1
                self._until = self._clock() + self._delay

    @property
    def blocked(self):
        with self._lock:
            return self._active > 0 or self._clock() < self._until

    def stream(self, send, targets):
        with self._lock:
            if not self.blocked:
                send(targets)
