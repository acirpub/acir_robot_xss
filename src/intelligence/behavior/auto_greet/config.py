"""Settings for one auto_greet instance."""
from dataclasses import dataclass

try:
    from ....capabilities._support import config_path, config_values
except ImportError:
    from capabilities._support import config_path, config_values
from ...config import overlay


@dataclass(frozen=True)
class Detection:
    min_confidence: float = .65
    min_face_width_ratio: float = .10
    center_x_min: float = .25
    center_x_max: float = .75


@dataclass(frozen=True)
class Presence:
    appear_seconds: float = .7
    disappear_seconds: float = 5.
    max_observation_age_seconds: float = .5


@dataclass(frozen=True)
class Policy:
    cooldown_seconds: float = 30.
    max_wait_seconds: float = 3.
    quiet_seconds: float = 1.
    once_per_visit: bool = True


@dataclass(frozen=True)
class Identity:
    enabled: bool = True
    wait_seconds: float = 1.5
    greet_unknown: bool = True
    person_cooldown_seconds: float = 300.


@dataclass(frozen=True)
class Welcome:
    enabled: bool = True
    random: bool = True
    greetings: tuple[str, ...] = ("您好，很高兴见到您！", "您好，我是小算算！")
    known_greetings: tuple[str, ...] = (
        "{salutation}，您好！", "{salutation}，很高兴见到您！", "{salutation}，欢迎您的到来！",
    )


@dataclass(frozen=True)
class Expression:
    enabled: bool = True
    name: str = "happy"
    restore_previous: bool = True


@dataclass(frozen=True)
class Motion:
    enabled: bool = True
    gesture: str = "greet"


@dataclass(frozen=True)
class AutoGreetConfig:
    detection: Detection = Detection()
    presence: Presence = Presence()
    policy: Policy = Policy()
    speech: Welcome = Welcome()
    expression: Expression = Expression()
    motion: Motion = Motion()
    identity: Identity = Identity()

    def __post_init__(self):
        d, p, rules = self.detection, self.presence, self.policy
        if not (0 <= d.min_confidence <= 1 and 0 < d.min_face_width_ratio <= 1
                and 0 <= d.center_x_min < d.center_x_max <= 1):
            raise ValueError("Invalid face confidence, size or center limits")
        if not (0 < p.appear_seconds <= 60 and 0 < p.disappear_seconds <= 600
                and 0 < p.max_observation_age_seconds <= 5):
            raise ValueError("Invalid face observation timing")
        if not (0 <= rules.cooldown_seconds <= 86400 and 0 <= rules.max_wait_seconds <= 60
                and 0 <= rules.quiet_seconds <= 60):
            raise ValueError("Invalid auto_greet timing")
        if not rules.once_per_visit and rules.cooldown_seconds < 5:
            raise ValueError("Repeated greetings require at least 5 seconds of cooldown")
        if not self.speech.greetings or any(not s.strip() or len(s) > 200
                                             for s in self.speech.greetings):
            raise ValueError("Expected nonempty welcome messages of at most 200 characters")
        if not (0 <= self.identity.wait_seconds <= 10
                and 0 <= self.identity.person_cooldown_seconds <= 86400):
            raise ValueError("Invalid identity timing")
        if not self.speech.known_greetings:
            raise ValueError("Expected at least one personalized greeting")
        for template in self.speech.known_greetings:
            rest = template.replace("{salutation}", "")
            if (template.count("{salutation}") != 1 or "{" in rest or "}" in rest
                    or len(rest) > 136):
                raise ValueError("Known greetings require one {salutation} and at most 136 other characters")
        if not self.expression.name.isidentifier():
            raise ValueError("Expected expression name")
        if self.motion.gesture not in ("greet", "wave_right_hand", "wave_left_hand"):
            raise ValueError("Only arm waving gestures are supported by auto_greet")
        if not any(x.enabled for x in (self.speech, self.motion, self.expression)):
            raise ValueError("Enable at least one greeting output")

    @classmethod
    def from_yaml(cls, path=None):
        _, values = config_values(path or config_path("intelligence/behavior", "auto_greet.yaml"))
        return overlay(cls(), values)
