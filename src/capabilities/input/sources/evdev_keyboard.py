from collections import deque
import select
import time

from ...types import CapabilityError, Code
from .base import InputSource, RawKeyEvent


class EvdevKeyboard(InputSource):
    source_name = "keyboard"

    def __init__(self, config):
        try:
            import evdev
        except ImportError as exc:
            raise CapabilityError(Code.UNSUPPORTED, "evdev is required for the Linux keyboard input backend") from exc

        candidates = [config.device_path] if config.device_path else sorted(evdev.list_devices())
        matched = None
        rejected = []
        for path in candidates:
            if not path:
                continue
            try:
                device = evdev.InputDevice(path)
            except OSError as exc:
                rejected.append(f"{path}: {exc}")
                continue
            info = device.info
            name_ok = not config.name_contains or config.name_contains.casefold() in (device.name or "").casefold()
            vendor_ok = config.vendor_id is None or info.vendor == config.vendor_id
            product_ok = config.product_id is None or info.product == config.product_id
            keyboard_ok = True
            if config.keyboard_only:
                key_capabilities = set(device.capabilities().get(evdev.ecodes.EV_KEY, ()))
                configured_codes = {
                    evdev.ecodes.ecodes[code]
                    for code in config.controls
                    if code in evdev.ecodes.ecodes
                }
                # A keyboard need not contain every configured key (for example,
                # a separate numeric keypad), but must expose at least one of them.
                keyboard_ok = bool(key_capabilities & configured_codes)
            if name_ok and vendor_ok and product_ok and keyboard_ok:
                matched = device
                break
            device.close()
        if matched is None:
            detail = "; ".join(rejected) if rejected else "no matching event device"
            raise CapabilityError(Code.NOT_READY, f"Keyboard input device not found: {detail}")

        self._evdev = evdev
        self._device = matched
        self._pending = deque()
        self.device_path = matched.path
        self.device_name = matched.name or ""
        self._grabbed = False
        try:
            if config.grab_device:
                matched.grab()
                self._grabbed = True
        except Exception:
            matched.close()
            raise

    def read_event(self, timeout):
        if self._pending:
            return self._pending.popleft()
        readable, _, _ = select.select([self._device.fd], [], [], timeout)
        if not readable:
            return None
        for event in self._device.read():
            if event.type != self._evdev.ecodes.EV_KEY:
                continue
            code = self._evdev.ecodes.KEY.get(event.code, f"KEY_{event.code}")
            if isinstance(code, list):
                code = code[0]
            kind = {0: "released", 1: "pressed", 2: "repeat"}.get(event.value)
            if kind:
                self._pending.append(RawKeyEvent(str(code), kind, event.timestamp(), time.monotonic()))
        return self._pending.popleft() if self._pending else None

    def close(self):
        device, self._device = getattr(self, "_device", None), None
        if device is None:
            return
        if self._grabbed:
            try:
                device.ungrab()
            except OSError:
                pass
        device.close()
