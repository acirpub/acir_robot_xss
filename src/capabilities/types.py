"""Generic result contracts shared by capabilities and intelligence."""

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
