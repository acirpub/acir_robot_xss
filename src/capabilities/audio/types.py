"""ROS-independent audio contracts."""

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class AudioFrame:
    sequence: int
    timestamp: float
    monotonic_time: float
    samples: Any
    sample_rate: int
    channels: int
    status: str = ""
