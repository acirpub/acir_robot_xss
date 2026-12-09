"""Joint command, feedback and capability contracts."""

from dataclasses import dataclass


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
