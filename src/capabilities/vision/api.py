from dataclasses import dataclass
from pathlib import Path
import math
import os
import threading
import time
import numpy as np
from .._support import Capability, DeviceLock, Events, config_path, config_values, positive, relative_path
from ..types import CapabilityError, Code
from .types import VisionFrame


@dataclass(frozen=True)
class VisionConfig:
    device: int | str = 0
    backend: str = "auto"
    width: int = 640
    height: int = 480
    fps: float = 30
    pixel_format: str = "MJPG"
    reconnect_interval: float = 2
    max_frame_age: float = 2
    calibration_file: str | None = None

    def __post_init__(self):
        if isinstance(self.device, bool) or not isinstance(self.device, (int, str)):
            raise ValueError("Vision device must be an index or path")
        if isinstance(self.device, int) and self.device < 0 or isinstance(self.device, str) and not self.device:
            raise ValueError("Invalid vision device")
        if type(self.width) is not int or type(self.height) is not int or min(self.width, self.height) <= 0:
            raise ValueError("Vision size must be positive integers")
        if self.backend not in {"auto", "v4l2", "dshow", "msmf"}:
            raise ValueError("Unknown vision backend")
        if len(self.pixel_format) != 4:
            raise ValueError("pixel_format must be FOURCC")
        for key in ("fps", "reconnect_interval", "max_frame_age"):
            positive(getattr(self, key), key)

    @classmethod
    def from_yaml(cls, path):
        base, data = config_values(path)
        if data.get("calibration_file"):
            data["calibration_file"] = str(relative_path(base, data["calibration_file"]))
        return cls(**data)


def device_identity(device):
    if os.name == "nt":
        # Different Windows backend identifiers can alias one physical vision.
        # Conservative host-wide lock until backend stable-ID enumeration exists.
        return "vision:windows-capture"
    if isinstance(device, int) or str(device).isdigit():
        device = f"/dev/video{device}"
    return "vision:" + os.path.realpath(str(device))


class OpenCVCapture:
    def __init__(self, config):
        import cv2
        backend = {"auto": cv2.CAP_ANY, "v4l2": cv2.CAP_V4L2,
                   "dshow": cv2.CAP_DSHOW, "msmf": cv2.CAP_MSMF}[config.backend]
        self.cap = cv2.VideoCapture(config.device, backend)
        try:
            if not self.cap.isOpened():
                raise OSError(f"Cannot open vision {config.device}")
            self.cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*config.pixel_format))
            self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, config.width)
            self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, config.height)
            self.cap.set(cv2.CAP_PROP_FPS, config.fps)
            self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        except Exception:
            self.cap.release()
            raise

    def read(self):
        ok, image = self.cap.read()
        if not ok:
            raise OSError("Vision produced no frame")
        return image

    def close(self):
        self.cap.release()


class Vision(Capability):
    def __init__(self, config=None, *, capture_factory=None):
        super().__init__()
        self.config = config or VisionConfig.from_yaml(config_path("vision"))
        self._factory = capture_factory or OpenCVCapture
        self._device_lock = DeviceLock(device_identity(self.config.device))
        self._stop = threading.Event()
        self._frames = Events()
        self._thread = None
        self._latest = None
        self._sequence = 0
        self._fps = 0.
        self._stream_state = "STOPPED"
        self._close_error = None

    def start(self):
        with self._guard:
            if self.state == "READY":
                return
            if self._thread and self._thread.is_alive():
                raise CapabilityError(Code.BUSY, "Previous vision worker is still running")
            self._device_lock.acquire()
            self._stop.clear()
            self._latest = None
            self._close_error = None
            self.state, self._stream_state = "READY", "STARTING"
            self._thread = threading.Thread(target=self._capture, daemon=True, name="vision-capture")
            self._thread.start()

    def _capture(self):
        capture = None
        count, began = 0, time.monotonic()
        try:
            while not self._stop.is_set():
                try:
                    if capture is None:
                        capture = self._factory(self.config)
                    image = np.asarray(capture.read())
                    if image.dtype != np.uint8 or image.ndim != 3 or image.shape[2] != 3 or image.size == 0:
                        raise ValueError("Vision must produce nonempty uint8 BGR frames")
                    image = np.array(image, copy=True)
                    image.setflags(write=False)
                    now = time.monotonic()
                    with self._guard:
                        self._sequence += 1
                        frame = VisionFrame(self._sequence, time.time(), now, image)
                        self._latest, self._stream_state, self.last_error = frame, "STREAMING", ""
                        count += 1
                        if now - began >= 1:
                            self._fps = count / (now - began); count, began = 0, now
                    self._frames.publish(frame)
                except Exception as exc:
                    with self._guard:
                        self.last_error, self._stream_state, self._fps = str(exc), "RECONNECTING", 0.
                        self._latest = None
                    if capture is not None:
                        capture.close(); capture = None
                    self._stop.wait(self.config.reconnect_interval)
        except Exception as exc:
            self.last_error, self._stream_state = str(exc), "ERROR"
        finally:
            if capture is not None:
                try:
                    capture.close()
                except Exception as exc:
                    self._close_error = exc
                    self.last_error, self._stream_state = str(exc), "ERROR"

    def get_latest_frame(self, max_age=None):
        with self._guard:
            self._require_ready()
            age = self.config.max_frame_age if max_age is None else positive(max_age, "max_age")
            if self._latest is None or time.monotonic() - self._latest.monotonic_time > age:
                raise CapabilityError(Code.NOT_READY, "No fresh vision frame")
            return self._latest

    def subscribe_frames(self, callback, capacity=1):
        return self._frames.subscribe(callback, capacity)

    def get_status(self):
        with self._guard:
            fresh = self._latest and time.monotonic() - self._latest.monotonic_time <= self.config.max_frame_age
            shape = self._latest.image.shape if self._latest else (0, 0)
            return dict(state=self._stream_state if fresh or self._stream_state != "STREAMING" else "ERROR",
                        lifecycle=self.state, width=shape[1], height=shape[0], fps=self._fps if fresh else 0.,
                        last_error=self.last_error)

    def get_capabilities(self):
        # OpenCV cannot reliably enumerate all UVC profiles on both platforms.
        return dict(code=Code.UNSUPPORTED, profiles=[], encoding="bgr8",
                    message="Use OS device tools to enumerate profiles; status reports observed size")

    def get_calibration(self):
        if not self.config.calibration_file:
            return dict(calibrated=False)
        _, data = config_values(self.config.calibration_file)
        status = self.get_status()
        if (data.get("image_width"), data.get("image_height")) != (status["width"], status["height"]):
            raise CapabilityError(Code.INVALID_ARGUMENT, "Calibration resolution does not match current frames")
        for key, size in (("camera_matrix", 9), ("distortion_coefficients", None)):
            values = data.get(key, {}).get("data", [])
            if not values or size and len(values) != size or not all(math.isfinite(float(x)) for x in values):
                raise CapabilityError(Code.INVALID_ARGUMENT, f"Invalid calibration {key}")
        if data["camera_matrix"]["data"][0] <= 0:
            raise CapabilityError(Code.INVALID_ARGUMENT, "Invalid focal length")
        return dict(calibrated=True, calibration=data)

    def close(self):
        with self._guard:
            self.state = "STOPPING"
            self._stop.set()
            thread = self._thread
        if thread:
            thread.join(5)
            if thread.is_alive():
                self.state = "ERROR"
                raise CapabilityError(Code.TIMEOUT, "Capture is blocked; device lock retained")
        if self._close_error:
            self.state = "ERROR"
            raise CapabilityError(Code.DEVICE_ERROR, f"Vision close failed; lock retained: {self._close_error}")
        self._frames.close()
        with self._guard:
            self._latest = None
            self._device_lock.release()
            self.state, self._stream_state = "STOPPED", "STOPPED"

    stop = close
