"""Immutable semantic event envelope shared across system layers."""

from dataclasses import dataclass, field
import time
import uuid
from typing import Any, Mapping


@dataclass(frozen=True)
class Event:
    event_type: str
    source: str
    payload: Mapping[str, Any] = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)
    event_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    priority: int = 0
    confidence: float | None = None
    subject_id: str | None = None
    correlation_id: str | None = None

    def __post_init__(self):
        if not self.event_type or not self.source:
            raise ValueError("event_type and source must not be empty")
        if self.confidence is not None and not 0 <= self.confidence <= 1:
            raise ValueError("confidence must be between 0 and 1")
