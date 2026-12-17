"""Stable contracts produced by visual face perception."""

from dataclasses import dataclass


@dataclass(frozen=True)
class FaceDetection:
    track_id: int
    bbox: tuple[float, float, float, float]
    confidence: float
    timestamp: float
    frame_sequence: int
    image_width: int
    image_height: int
    confirmed: bool = True
    landmarks: tuple[tuple[float, float], ...] = ()
    person_id: str = ""
    identity_pending: bool = False

    @property
    def center(self):
        x, y, width, height = self.bbox
        return x + width / 2, y + height / 2

    @property
    def center_normalized(self):
        x, y = self.center
        return x / self.image_width, y / self.image_height

    @property
    def area_normalized(self):
        return self.bbox[2] * self.bbox[3] / (self.image_width * self.image_height)


@dataclass(frozen=True)
class FaceObservation:
    faces: tuple[FaceDetection, ...]
    target: FaceDetection | None
    timestamp: float
    monotonic_time: float
    frame_sequence: int

