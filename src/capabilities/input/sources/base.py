from dataclasses import dataclass


@dataclass(frozen=True)
class RawKeyEvent:
    key_code: str
    event_type: str
    timestamp: float
    monotonic_time: float


class InputSource:
    source_name = "unknown"
    device_path = ""
    device_name = ""

    def read_event(self, timeout):
        raise NotImplementedError

    def close(self):
        raise NotImplementedError
