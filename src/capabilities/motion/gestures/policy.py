from contextlib import contextmanager
import threading
import time

from ...types import CapabilityError, Code


class GesturePolicy:
    """Process-local gesture exclusion and monotonic cooldown tracking."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._last_started = {}

    @contextmanager
    def claim(self, name: str, cooldown: float = 0):
        if not self._lock.acquire(blocking=False):
            raise CapabilityError(Code.BUSY, "Another gesture is already running")
        try:
            now = self._clock()
            remaining = cooldown - (now - self._last_started.get(name, float("-inf")))
            if remaining > 0:
                raise CapabilityError(Code.BUSY, f"Gesture cooldown active: {name} ({remaining:.1f}s)")
            self._last_started[name] = now
            yield
        finally:
            self._lock.release()
