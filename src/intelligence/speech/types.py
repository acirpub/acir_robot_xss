"""Semantic speech result contracts."""

from dataclasses import dataclass


@dataclass(frozen=True)
class AsrResult:
    utterance_id: str
    text: str
    timestamp: float
    # Voiced portions of the captured utterance, in host monotonic seconds.
    speech_intervals: tuple[tuple[float, float], ...] = ()
