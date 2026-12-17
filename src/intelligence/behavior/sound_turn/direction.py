"""Map calibrated array samples into the logical head-yaw coordinate system."""
from dataclasses import dataclass
import math
import re

try:
    from ....capabilities._support import config_path, config_values
except ImportError:
    from capabilities._support import config_path, config_values


def normalize(text):
    return re.sub(r"[\W_]+", "", re.sub(r"<\|.*?\|>", "", text)).casefold()


@dataclass(frozen=True)
class SoundTurnConfig:
    trigger: str = "greeting"
    phrases: tuple[str, ...] = ("你好", "小算算你好", "你好小算算", "你好算算", "算算你好")
    mount: str = "head"
    front_deg: float = 82.
    sign: int = 1
    sample_hz: float = 10.
    max_age_seconds: float = 8.
    cooldown_seconds: float = 5.
    max_spread_deg: float = 25.
    dead_zone_deg: float = 8.
    max_target_deg: float = 130.
    speed_deg_s: float = 40.
    hold_seconds: float = 1.

    def __post_init__(self):
        if self.trigger not in ("greeting", "speech") or self.mount not in ("head", "body"):
            raise ValueError("Invalid sound trigger or microphone mount")
        if not isinstance(self.phrases, (list, tuple)) or not self.phrases or any(
                not isinstance(p, str) or not normalize(p) for p in self.phrases):
            raise ValueError("Expected nonempty greeting phrases")
        object.__setattr__(self, "phrases", tuple(normalize(p) for p in self.phrases))
        if type(self.sign) is not int or self.sign not in (-1, 1) or not 0 <= self.front_deg < 360:
            raise ValueError("Check microphone calibration")
        if not (1 <= self.sample_hz <= 30 and 0 < self.max_age_seconds <= 30
                and 0 <= self.cooldown_seconds <= 300 and 0 < self.max_spread_deg <= 45
                and 0 <= self.dead_zone_deg <= 30 and 0 < self.max_target_deg <= 130
                and 0 < self.speed_deg_s <= 60 and 0 <= self.hold_seconds <= 3):
            raise ValueError("Invalid sound turn thresholds")

    @classmethod
    def from_yaml(cls, path=None):
        _, data = config_values(path or config_path("intelligence/behavior", "sound_turn.yaml"))
        return cls(**data)


def signed(angle):
    return (angle + 180.) % 360. - 180.


def absolute_yaw(config, angle, yaw):
    base = yaw if config.mount == "head" else 0.
    return signed(base - config.sign * (angle - config.front_deg))


def _estimate(samples, spread):
    x = sum(math.cos(math.radians(a)) for _, a in samples)
    y = sum(math.sin(math.radians(a)) for _, a in samples)
    mean = math.degrees(math.atan2(y, x))
    if math.hypot(x, y) / len(samples) >= .85 and all(
            abs(signed(a - mean)) <= spread for _, a in samples):
        return mean
    return None


def direction(samples, spread):
    """Circular mean, accepting a dominant cluster only with >=70% support."""
    if len(samples) < 3 or samples[-1][0] - samples[0][0] < .1 - 1e-6:
        return None
    target = _estimate(samples, spread)
    if target is not None:
        return target
    cluster = max(([s for s in samples if abs(signed(s[1] - pivot)) <= spread]
                   for _, pivot in samples), key=len)
    if (len(cluster) >= max(3, .7 * len(samples))
            and cluster[-1][0] - cluster[0][0] >= .2 - 1e-6):
        return _estimate(cluster, spread)
    return None
