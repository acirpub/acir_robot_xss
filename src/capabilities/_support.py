"""Small shared mechanisms, not multi-client scheduling or policy."""
import hashlib
import logging
import math
import os
from pathlib import Path
import queue
import sys
import tempfile
import threading
import time
import uuid
from .types import CapabilityError, Code, Result

log = logging.getLogger(__name__)


def positive(value, name, allow_zero=False):
    value = float(value)
    if not math.isfinite(value) or (value < 0 if allow_zero else value <= 0):
        raise CapabilityError(Code.INVALID_ARGUMENT, f"{name} must be finite and {'nonnegative' if allow_zero else 'positive'}")
    return value


def config_values(path):
    import yaml
    path = Path(path).resolve()
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Expected configuration mapping: {path}")
    return path.parent, data


def config_path(module, filename="config.yaml"):
    """Locate shared config or the active hardware profile's module config."""
    override = os.environ.get("ACIR_ROBOT_XSS_CONFIG_DIR", "").strip()
    roots = []
    if override:
        roots.append(Path(override).expanduser())
    source = Path(__file__).resolve()
    roots.extend(parent / "configs" for parent in source.parents)
    roots.append(Path(sys.prefix) / "share" / "acir_robot_xss" / "configs")
    roots.append(Path.cwd() / "configs")
    candidates = []
    for root in roots:
        candidate = root / module / filename
        candidates.append(candidate)
        if candidate.is_file():
            return candidate.resolve()
        if filename != "config.yaml":
            continue
        selector = root / "robot.yaml"
        if not selector.is_file():
            continue
        _, robot = config_values(selector)
        profile = robot.get("profile")
        if not isinstance(profile, str) or not profile or Path(profile).name != profile:
            raise ValueError(f"Invalid profile in {selector}: {profile!r}")
        profile_path = root / "profiles" / f"{profile}.yaml"
        _, profile_data = config_values(profile_path)
        mappings = profile_data.get("configs", {})
        value = mappings.get(module) if isinstance(mappings, dict) else None
        if not isinstance(value, str) or not value:
            raise ValueError(f"Profile {profile} does not define configs.{module}")
        candidate = relative_path(profile_path.parent, value)
        candidates.append(candidate)
        if candidate.is_file():
            return candidate.resolve()
        raise FileNotFoundError(f"Profile configuration not found: {candidate}")
    searched = ", ".join(str(path) for path in candidates)
    raise FileNotFoundError(f"Central configuration not found: {module}/{filename}; searched: {searched}")


def relative_path(base, value):
    value = str(value)
    if value.startswith("@package/"):
        return (Path(__file__).resolve().parents[1] / value.removeprefix("@package/")).resolve()
    path = Path(value).expanduser()
    return path.resolve() if path.is_absolute() else (base / path).resolve()


class DeviceLock:
    """Cooperative OS lock, held until hardware has actually closed.

    Lock files persist intentionally: unlinking permits two different inodes to
    be locked concurrently. OS ownership, not file existence, indicates use.
    """
    _guard = threading.Lock()
    _owned = set()

    def __init__(self, identity):
        self.identity = identity
        self._file = None

    def acquire(self):
        with self._guard:
            if self._file:
                return
            if self.identity in self._owned:
                raise CapabilityError(Code.BUSY, f"Resource already owned: {self.identity}")
            root = Path(tempfile.gettempdir()) / "acir_robot_xss_locks"
            root.mkdir(exist_ok=True)
            path = root / (hashlib.sha256(self.identity.encode()).hexdigest() + ".lock")
            file = path.open("a+b")
            try:
                if os.name == "nt":
                    import msvcrt
                    file.seek(0, 2)
                    if file.tell() == 0:
                        file.write(b"\0"); file.flush()
                    file.seek(0)
                    msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                file.close()
                raise CapabilityError(Code.BUSY, f"Resource already owned: {self.identity}") from exc
            self._file = file
            self._owned.add(self.identity)

    def release(self):
        with self._guard:
            if self._file is None:
                return
            file, self._file = self._file, None
            try:
                if os.name == "nt":
                    import msvcrt
                    file.seek(0); msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(file.fileno(), fcntl.LOCK_UN)
            finally:
                file.close()
                self._owned.discard(self.identity)


class Subscription:
    def __init__(self, callback, capacity):
        self.callback = callback
        self.queue = queue.Queue(capacity)
        self.stopped = threading.Event()
        self.dropped = 0
        self.thread = threading.Thread(target=self._run, daemon=True, name="capability-subscriber")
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
                log.exception("Subscriber callback failed")

    def close(self):
        self.stopped.set()
        if threading.current_thread() is not self.thread:
            self.thread.join(timeout=1)

    cancel = close


class Events:
    def __init__(self):
        self._subscriptions = []
        self._lock = threading.Lock()

    def subscribe(self, callback, capacity=1):
        if not callable(callback) or capacity < 1:
            raise ValueError("Invalid subscription")
        sub = Subscription(callback, capacity)
        with self._lock:
            self._subscriptions = [s for s in self._subscriptions if not s.stopped.is_set()]
            self._subscriptions.append(sub)
        return sub

    def publish(self, value):
        with self._lock:
            subscribers = tuple(self._subscriptions)
        for sub in subscribers:
            sub.push(value)

    def close(self):
        with self._lock:
            subscribers, self._subscriptions = self._subscriptions, []
        for sub in subscribers:
            sub.close()


class Task:
    """Native task. Cancellation is a request; completion follows cleanup."""
    def __init__(self):
        self.id = uuid.uuid4().hex
        self.cancelled = threading.Event()
        self._done = threading.Event()
        self._result = None
        self.feedback = None
        self.state = "ACCEPTED"
        self._thread = None

    def launch(self, work):
        def run():
            self.state = "RUNNING"
            try:
                result = work(self)
            except CapabilityError as exc:
                result = Result(exc.code, str(exc))
            except Exception as exc:
                log.exception("Capability task failed")
                result = Result(Code.DEVICE_ERROR, str(exc))
            self._result = result
            self.state = "SUCCEEDED" if result.code == Code.OK else "CANCELLED" if result.code == Code.CANCELLED else "FAILED"
            self._done.set()
        self._thread = threading.Thread(target=run, daemon=True, name=f"capability-task-{self.id[:6]}")
        self._thread.start()
        return self

    def cancel(self):
        if not self.done:
            self.cancelled.set()

    @property
    def done(self):
        return self._done.is_set()

    def wait(self, timeout=None):
        if not self._done.wait(timeout):
            raise TimeoutError("Client wait timed out; task is still running. Use cancel() explicitly.")
        return self._result


class Capability:
    def __init__(self):
        self._guard = threading.RLock()
        self.state = "STOPPED"
        self.last_error = ""

    def _require_ready(self):
        if self.state != "READY":
            raise CapabilityError(Code.NOT_READY, f"Capability is {self.state}: {self.last_error}")

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *_):
        self.close()
