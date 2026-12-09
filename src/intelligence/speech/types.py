"""Semantic speech result contracts."""

from dataclasses import dataclass


@dataclass(frozen=True)
class AsrResult:
    utterance_id: str
    text: str
    timestamp: float
