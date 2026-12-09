"""Bounded asynchronous in-process event delivery."""

import logging
import queue
import threading


log = logging.getLogger(__name__)


class Subscription:
    def __init__(self, callback, capacity):
        self.callback = callback
        self.queue = queue.Queue(capacity)
        self.stopped = threading.Event()
        self.dropped = 0
        self.thread = threading.Thread(
            target=self._run, daemon=True, name="event-subscriber"
        )
        self.thread.start()

    def push(self, value):
        if self.stopped.is_set():
            return
        try:
            self.queue.put_nowait(value)
        except queue.Full:
            try:
                self.queue.get_nowait()
            except queue.Empty:
                pass
            self.dropped += 1
            try:
                self.queue.put_nowait(value)
            except queue.Full:
                self.dropped += 1

    def _run(self):
        while not self.stopped.is_set():
            try:
                item = self.queue.get(timeout=.1)
            except queue.Empty:
                continue
            try:
                self.callback(item)
            except Exception:
                log.exception("Event subscriber callback failed")

    def close(self):
        self.stopped.set()
        if threading.current_thread() is not self.thread:
            self.thread.join(timeout=1)

    cancel = close


class EventBus:
    def __init__(self):
        self._subscriptions = []
        self._lock = threading.Lock()

    def subscribe(self, callback, capacity=1):
        if not callable(callback) or capacity < 1:
            raise ValueError("Invalid subscription")
        subscription = Subscription(callback, capacity)
        with self._lock:
            self._subscriptions = [
                item for item in self._subscriptions if not item.stopped.is_set()
            ]
            self._subscriptions.append(subscription)
        return subscription

    def publish(self, value):
        with self._lock:
            subscribers = tuple(self._subscriptions)
        for subscription in subscribers:
            subscription.push(value)

    def close(self):
        with self._lock:
            subscribers, self._subscriptions = self._subscriptions, []
        for subscription in subscribers:
            subscription.close()
