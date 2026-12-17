"""Face perception service consuming an already-owned Vision capability."""

from dataclasses import dataclass
import logging
import threading
import time

try:
    from ....capabilities._support import (
        Capability, Events, config_path, config_values, relative_path,
    )
    from ....capabilities.types import CapabilityError, Code
except ImportError:
    from capabilities._support import (
        Capability, Events, config_path, config_values, relative_path,
    )
    from capabilities.types import CapabilityError, Code

from .face_detection import (
    BuffaloSDetector,
    OpenCVHaarDetector,
    YuNetONNXDetector,
)
from .face_tracking import FaceTracker
from .types import FaceObservation


log = logging.getLogger(__name__)


@dataclass(frozen=True)
class FacePerceptionConfig:
    backend: str = "yunet_onnx"
    max_detection_hz: float = 12
    detection_width: int = 320
    detection_height: int = 240
    cascade_file: str | None = None
    scale_factor: float = 1.1
    min_neighbors: int = 5
    min_face_size: int = 48
    model_file: str | None = None
    buffalo_model_file: str = "~/.insightface/models/buffalo_s/det_500m.onnx"
    buffalo_input_width: int = 640
    buffalo_input_height: int = 640
    providers: tuple[str, ...] = ("CUDAExecutionProvider", "CPUExecutionProvider")
    require_gpu: bool = True
    score_threshold: float = .7
    nms_threshold: float = .3
    top_k: int = 5000
    iou_threshold: float = .2
    confirm_hits: int = 2
    max_missed_frames: int = 8
    smoothing_alpha: float = .35
    target_policy: str = "sticky"

    def __post_init__(self):
        if self.backend not in {
            "opencv_haar", "yunet_onnx", "buffalo_s",
        }:
            raise ValueError(f"Unsupported face detector backend: {self.backend}")
        if self.max_detection_hz <= 0 or self.scale_factor <= 1:
            raise ValueError("Invalid face detector rate or scale_factor")
        if (type(self.detection_width) is not int or self.detection_width <= 0 or
                type(self.detection_height) is not int or self.detection_height <= 0):
            raise ValueError("Detection width and height must be positive integers")
        if self.min_neighbors < 1 or self.min_face_size < 1:
            raise ValueError("Invalid face detector size thresholds")
        if not self.providers:
            raise ValueError("At least one ONNX execution provider is required")
        if not 0 < self.score_threshold <= 1 or not 0 < self.nms_threshold <= 1:
            raise ValueError("Invalid YuNet score or NMS threshold")
        if self.top_k < 1:
            raise ValueError("YuNet top_k must be positive")
        if (self.buffalo_input_width <= 0 or
                self.buffalo_input_height <= 0 or
                self.buffalo_input_width % 32 or
                self.buffalo_input_height % 32):
            raise ValueError(
                "InsightFace input dimensions must be positive multiples of 32"
            )
        if self.target_policy not in {"largest", "nearest_center", "sticky"}:
            raise ValueError(f"Unsupported face target policy: {self.target_policy}")

    @classmethod
    def from_yaml(cls, path=None):
        path = path or config_path(
            "intelligence/perception/vision", "face_detection.yaml"
        )
        base, data = config_values(path)
        data = dict(data)
        if data.get("model_file"):
            data["model_file"] = str(relative_path(base, data["model_file"]))
        if isinstance(data.get("providers"), list):
            data["providers"] = tuple(data["providers"])
        return cls(**data)


class FacePerception(Capability):
    def __init__(self, vision, config=None, *, detector=None):
        super().__init__()
        self.vision = vision
        self.config = config or FacePerceptionConfig.from_yaml()
        self.detector = detector
        self.tracker = FaceTracker(
            iou_threshold=self.config.iou_threshold,
            confirm_hits=self.config.confirm_hits,
            max_missed_frames=self.config.max_missed_frames,
            smoothing_alpha=self.config.smoothing_alpha,
            target_policy=self.config.target_policy,
        )
        self._observations = Events()
        self._subscription = None
        self._latest = None
        self._last_detection = 0.0
        self._process_guard = threading.Lock()
        self._recognizer = None
        self._next_error_log = 0.0

    def start(self):
        with self._guard:
            if self.state == "READY":
                return
            if getattr(self.vision, "state", None) != "READY":
                raise CapabilityError(Code.NOT_READY, "Vision must be started first")
            if self.detector is None:
                if self.config.backend == "yunet_onnx":
                    self.detector = YuNetONNXDetector(
                        model_file=self.config.model_file,
                        providers=self.config.providers,
                        require_gpu=self.config.require_gpu,
                        score_threshold=self.config.score_threshold,
                        nms_threshold=self.config.nms_threshold,
                        top_k=self.config.top_k,
                    )
                elif self.config.backend == "buffalo_s":
                    self.detector = BuffaloSDetector(
                        model_file=self.config.buffalo_model_file,
                        providers=self.config.providers,
                        require_gpu=self.config.require_gpu,
                        score_threshold=self.config.score_threshold,
                        nms_threshold=self.config.nms_threshold,
                        input_width=self.config.buffalo_input_width,
                        input_height=self.config.buffalo_input_height,
                        top_k=self.config.top_k,
                    )
                else:
                    self.detector = OpenCVHaarDetector(
                        cascade_file=self.config.cascade_file,
                        scale_factor=self.config.scale_factor,
                        min_neighbors=self.config.min_neighbors,
                        min_face_size=self.config.min_face_size,
                    )
            if self.config.backend == "buffalo_s" and hasattr(self.detector, "detect_with_landmarks"):
                try:
                    from .face_recognition import FaceRecognitionConfig, FaceRecognizer
                    settings = FaceRecognitionConfig.from_yaml()
                    if settings.enabled:
                        self._recognizer = FaceRecognizer(settings, self.config)
                except Exception as exc:
                    log.warning("Face identification disabled, keeping detection: %s", exc)
            self.tracker.reset()
            self._latest = None
            self._last_detection = 0.0
            self._next_error_log = 0.0
            self._subscription = self.vision.subscribe_frames(self._on_frame, capacity=1)
            self.state = "READY"

    def _on_frame(self, frame):
        if self.state != "READY" or not self._process_guard.acquire(blocking=False):
            return
        try:
            interval = 1.0 / self.config.max_detection_hz
            if frame.monotonic_time - self._last_detection < interval:
                return
            self._last_detection = frame.monotonic_time
            height, width = frame.image.shape[:2]
            detection_image = frame.image
            detection_width = self.config.detection_width
            detection_height = self.config.detection_height
            if (width, height) != (detection_width, detection_height):
                import cv2
                interpolation = (
                    cv2.INTER_AREA
                    if detection_width <= width and detection_height <= height
                    else cv2.INTER_LINEAR
                )
                detection_image = cv2.resize(
                    frame.image,
                    (detection_width, detection_height),
                    interpolation=interpolation,
                )
            recognizer = self._recognizer
            detect = self.detector.detect_with_landmarks if recognizer else self.detector.detect
            raw = detect(detection_image)
            if (width, height) != (detection_width, detection_height):
                scale_x = width / detection_width
                scale_y = height / detection_height
                raw = tuple(
                    (x * scale_x, y * scale_y, box_width * scale_x,
                     box_height * scale_y, confidence,
                     tuple((px * scale_x, py * scale_y) for px, py in extra[0]) if extra else ())
                    for x, y, box_width, box_height, confidence, *extra in raw
                )
            faces, target = self.tracker.update(
                raw,
                timestamp=frame.timestamp,
                frame_sequence=frame.sequence,
                image_width=width,
                image_height=height,
            )
            if recognizer:
                target = recognizer.observe(frame, target)
                if target is not None:
                    faces = tuple(target if f.track_id == target.track_id else f for f in faces)
            observation = FaceObservation(
                faces, target, frame.timestamp, frame.monotonic_time, frame.sequence
            )
            with self._guard:
                self._latest = observation
                self.last_error = ""
            self._observations.publish(observation)
        except Exception as exc:
            self.last_error = str(exc)
            now = time.monotonic()
            if now >= self._next_error_log:
                self._next_error_log = now + 5.0
                log.exception("Face perception frame failed")
            else:
                log.debug("Face perception frame failed: %s", exc, exc_info=True)
        finally:
            self._process_guard.release()

    def get_latest(self):
        with self._guard:
            self._require_ready()
            if self._latest is None:
                raise CapabilityError(Code.NOT_READY, "No face observation yet")
            return self._latest

    def subscribe(self, callback, capacity=1):
        return self._observations.subscribe(callback, capacity)

    def get_status(self):
        with self._guard:
            return {
                "state": self.state,
                "frame_sequence": self._latest.frame_sequence if self._latest else 0,
                "faces": len(self._latest.faces) if self._latest else 0,
                "detection_size": (
                    self.config.detection_width, self.config.detection_height
                ),
                "backend": self.config.backend,
                "providers": list(getattr(self.detector, "providers", ())),
                "target_id": (self._latest.target.track_id
                              if self._latest and self._latest.target else None),
                "last_error": self.last_error,
            }

    def close(self):
        with self._guard:
            subscription, self._subscription = self._subscription, None
            self.state = "STOPPING"
        if subscription:
            subscription.close()
        if self._recognizer:
            self._recognizer.close()
            self._recognizer = None
        self._observations.close()
        with self._guard:
            self._latest = None
            self.state = "STOPPED"

    stop = close

