"""Normalized physical input contracts without application semantics."""

from dataclasses import dataclass


@dataclass(frozen=True)
class InputEvent:
    source: str
    input_id: str
    key_code: str
    event_type: str
    timestamp: float
    monotonic_time: float
    duration_ms: float | None = None
