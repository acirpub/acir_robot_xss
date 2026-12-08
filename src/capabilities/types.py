"""ROS-independent native contracts; may later move into a contracts package."""
from dataclasses import dataclass
from enum import IntEnum
from typing import Any


class Code(IntEnum):
    OK = 0
    INVALID_ARGUMENT = 1
    UNSUPPORTED = 2
    NOT_READY = 3
    BUSY = 4
    TIMEOUT = 5
    DEVICE_ERROR = 6
    CANCELLED = 7
    OUT_OF_RANGE = 8


class CapabilityError(RuntimeError):
    def __init__(self, code: Code, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Result:
    code: Code = Code.OK
    message: str = ""
    data: Any = None


@dataclass(frozen=True)
class AsrResult:
    utterance_id: str
    text: str
    timestamp: float


@dataclass(frozen=True)
class AudioFrame:
    sequence: int
    timestamp: float
    monotonic_time: float
    samples: Any
    sample_rate: int
    channels: int
    status: str = ""


@dataclass(frozen=True)
class InputEvent:
    """A normalized physical input event without application semantics."""
    source: str
    input_id: str
    key_code: str
    event_type: str
    timestamp: float
    monotonic_time: float
    duration_ms: float | None = None


@dataclass(frozen=True)
class CameraFrame:
    sequence: int
    timestamp: float
    monotonic_time: float
    image: Any
    encoding: str = "bgr8"


@dataclass(frozen=True)
class JointTarget:
    name: str
    position: float
    velocity: float


@dataclass(frozen=True)
class JointStatus:
    name: str
    position: float
    target: float
    state: str
    position_valid: bool
    timestamp: float


@dataclass(frozen=True)
class JointCapability:
    name: str
    min_position: float
    max_position: float
    max_velocity: float
