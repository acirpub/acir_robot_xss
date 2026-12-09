"""Face-follow status contract (named to avoid shadowing stdlib types)."""

from dataclasses import dataclass


@dataclass(frozen=True)
class FaceFollowStatus:
    state: str
    enabled: bool
    paused: bool
    target_id: int | None
    last_seen_age: float | None
    last_command_time: float | None
    last_error: str = ""

