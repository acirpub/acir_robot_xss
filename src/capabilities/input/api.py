from dataclasses import dataclass, field
import os
import threading
import time

from .._support import Capability, DeviceLock, Events, config_path, config_values, positive
from ..types import CapabilityError, Code
from .types import InputEvent
from .sources import EvdevKeyboard


@dataclass(frozen=True)
class InputConfig:
    backend: str = "evdev"
    device_path: str | None = None
    name_contains: str | None = None
    vendor_id: int | None = None
    product_id: int | None = None
    keyboard_only: bool = True
    grab_device: bool = False
    controls: dict[str, str] = field(default_factory=lambda: {"KEY_ENTER": "enter"})
    debounce_ms: float = 80
    long_press_ms: float = 1500
    ignore_key_repeat: bool = True
    reconnect_interval: float = 2

    def __post_init__(self):
        if self.backend != "evdev":
            raise ValueError(f"Unsupported input backend: {self.backend}")
        if self.device_path is not None and (not isinstance(self.device_path, str) or not self.device_path):
            raise ValueError("device.path must be a nonempty string or null")
        if self.name_contains is not None and (not isinstance(self.name_contains, str) or not self.name_contains):
            raise ValueError("device.name_contains must be a nonempty string or null")
        for name in ("vendor_id", "product_id"):
            value = getattr(self, name)
            if value is not None and (type(value) is not int or not 0 <= value <= 0xFFFF):
                raise ValueError(f"device.{name} must be a USB integer ID or null")
        if (type(self.grab_device) is not bool or type(self.ignore_key_repeat) is not bool
                or type(self.keyboard_only) is not bool):
            raise ValueError("grab_device, keyboard_only and ignore_key_repeat must be booleans")
        if not isinstance(self.controls, dict) or not self.controls:
            raise ValueError("controls must be a nonempty key-code to input-id mapping")
        for code, input_id in self.controls.items():
            if not isinstance(code, str) or not code.startswith("KEY_"):
                raise ValueError(f"Invalid Linux key code: {code!r}")
            if not isinstance(input_id, str) or not input_id.strip():
                raise ValueError(f"Invalid input_id for {code}")
        positive(self.debounce_ms, "debounce_ms", allow_zero=True)
        positive(self.long_press_ms, "long_press_ms")
        positive(self.reconnect_interval, "reconnect_interval")

    @classmethod
    def from_yaml(cls, path):
        _, data = config_values(path)
        device = data.pop("device", {}) or {}
        if not isinstance(device, dict):
            raise ValueError("device must be a mapping")
        allowed = {"path", "name_contains", "vendor_id", "product_id", "keyboard_only"}
        unknown = set(device) - allowed
        if unknown:
            raise ValueError(f"Unknown input device settings: {sorted(unknown)}")
        data.update(device_path=device.get("path"), name_contains=device.get("name_contains"),
                    vendor_id=device.get("vendor_id"), product_id=device.get("product_id"),
                    keyboard_only=device.get("keyboard_only", True))
        return cls(**data)


def _device_identity(config):
    if config.device_path:
        selector = os.path.abspath(os.path.expanduser(config.device_path))
    else:
        selector = f"{config.name_contains or '*'}:{config.vendor_id}:{config.product_id}"
    return f"input:{config.backend}:{selector}"


class Input(Capability):
    """Own one input device and publish normalized, context-free events."""

    def __init__(self, config=None, *, source_factory=None):
        super().__init__()
        self.config = config or InputConfig.from_yaml(config_path("input"))
        self._source_factory = source_factory or EvdevKeyboard
        self._device_lock = DeviceLock(_device_identity(self.config))
        self._events = Events()
        self._stop = threading.Event()
        self._thread = None
        self._source = None
        self._stream_state = "STOPPED"
        self._device_path = ""
        self._device_name = ""
        self._pressed = {}
        self._last_press = {}
        self._event_count = 0
        self._dropped_raw = 0

    def start(self):
        with self._guard:
            if self.state == "READY":
                return
            if self._thread and self._thread.is_alive():
                raise CapabilityError(Code.BUSY, "Previous input worker is still running")
            self._device_lock.acquire()
            try:
                self._source = self._source_factory(self.config)
            except Exception:
                self._device_lock.release()
                raise
            self._stop.clear()
            self._pressed.clear()
            self._last_press.clear()
            self._device_path = getattr(self._source, "device_path", "")
            self._device_name = getattr(self._source, "device_name", "")
            self.last_error = ""
            self.state = self._stream_state = "READY"
            self._thread = threading.Thread(target=self._read_loop, daemon=True, name="input-reader")
            self._thread.start()

    def _publish(self, raw, input_id, event_type, duration_ms=None):
        event = InputEvent(
            source=getattr(self._source, "source_name", "keyboard"),
            input_id=input_id,
            key_code=raw.key_code,
            event_type=event_type,
            timestamp=raw.timestamp,
            monotonic_time=raw.monotonic_time,
            duration_ms=duration_ms,
        )
        self._event_count += 1
        self._events.publish(event)

    def _handle_raw(self, raw):
        input_id = self.config.controls.get(raw.key_code)
        if input_id is None:
            self._dropped_raw += 1
            return
        if raw.event_type == "repeat":
            if self.config.ignore_key_repeat:
                return
            self._publish(raw, input_id, "repeat")
            return
        if raw.event_type == "pressed":
            if raw.key_code in self._pressed:
                return
            last = self._last_press.get(raw.key_code)
            if last is not None and (raw.monotonic_time - last) * 1000 < self.config.debounce_ms:
                return
            self._last_press[raw.key_code] = raw.monotonic_time
            self._pressed[raw.key_code] = (raw.monotonic_time, input_id)
            self._publish(raw, input_id, "pressed")
            return
        if raw.event_type == "released":
            pressed = self._pressed.pop(raw.key_code, None)
            if pressed is None:
                return
            duration = max(0.0, (raw.monotonic_time - pressed[0]) * 1000)
            self._publish(raw, pressed[1], "released", duration)
            kind = "long_press" if duration >= self.config.long_press_ms else "short_press"
            self._publish(raw, pressed[1], kind, duration)

    def _read_loop(self):
        source = self._source
        try:
            while not self._stop.is_set():
                try:
                    raw = source.read_event(.1)
                    if raw is not None:
                        self._handle_raw(raw)
                except Exception as exc:
                    self.last_error = str(exc)
                    self._stream_state = "RECONNECTING"
                    try:
                        source.close()
                    except Exception:
                        pass
                    while not self._stop.wait(self.config.reconnect_interval):
                        try:
                            source = self._source_factory(self.config)
                        except Exception as reconnect_error:
                            self.last_error = str(reconnect_error)
                            continue
                        with self._guard:
                            self._source = source
                            self._device_path = getattr(source, "device_path", "")
                            self._device_name = getattr(source, "device_name", "")
                            self._pressed.clear()
                            self.last_error = ""
                            self._stream_state = "READY"
                        break
                    if self._stop.is_set():
                        break
        except Exception as exc:
            self.last_error = str(exc)
            self._stream_state = "ERROR"
        finally:
            try:
                source.close()
            except Exception as exc:
                self.last_error = str(exc)
                self._stream_state = "ERROR"

    def subscribe_events(self, callback, capacity=50):
        with self._guard:
            self._require_ready()
        return self._events.subscribe(callback, capacity)

    def get_status(self):
        with self._guard:
            return {
                "state": self._stream_state,
                "lifecycle": self.state,
                "backend": self.config.backend,
                "device_path": self._device_path,
                "device_name": self._device_name,
                "event_count": self._event_count,
                "ignored_event_count": self._dropped_raw,
                "last_error": self.last_error,
            }

    def get_capabilities(self):
        return {
            "backend": self.config.backend,
            "inputs": tuple(dict.fromkeys(self.config.controls.values())),
            "event_types": ("pressed", "released", "repeat", "short_press", "long_press"),
        }

    def close(self):
        with self._guard:
            if self.state == "STOPPED":
                return
            self.state = "STOPPING"
            self._stop.set()
            thread = self._thread
        if thread:
            thread.join(max(2.0, self.config.reconnect_interval + .5))
            if thread.is_alive():
                self.state = "ERROR"
                raise CapabilityError(Code.TIMEOUT, "Input worker did not stop; device lock retained")
        self._events.close()
        self._source = self._thread = None
        self._device_lock.release()
        self._stream_state = self.state = "STOPPED"
