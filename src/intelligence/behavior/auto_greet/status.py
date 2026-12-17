from dataclasses import dataclass


@dataclass(frozen=True)
class AutoGreetStatus:
    state: str
    enabled: bool
    paused: bool
    last_error: str
    target_id: int | None
    greeting_count: int
    last_greeting: str
    last_skip_reason: str
    cooldown_remaining: float
