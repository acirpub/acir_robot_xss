"""Backend-neutral face detector contract."""

from typing import Protocol


class FaceDetector(Protocol):
    def detect(self, image) -> tuple[tuple[float, float, float, float, float], ...]:
        """Return ``(x, y, width, height, confidence)`` detections."""

