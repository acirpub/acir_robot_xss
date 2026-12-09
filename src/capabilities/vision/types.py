"""Raw visual data contracts."""

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class VisionFrame:
    sequence: int
    timestamp: float
    monotonic_time: float
    image: Any
    encoding: str = "bgr8"
