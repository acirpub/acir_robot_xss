"""Face-follow controller above FacePerception and Motion."""

from dataclasses import dataclass
import logging
import math
import threading
import time

try:
    from ....capabilities._support import Capability, Events, config_path, config_values
    from ....capabilities.motion import JointTarget
    from ....capabilities.types import CapabilityError, Code
    from ....runtime import Event
except ImportError:
    from capabilities._support import Capability, Events, config_path, config_values
    from capabilities.motion import JointTarget
    from capabilities.types import CapabilityError, Code
    from runtime import Event

from .status import FaceFollowStatus


log = logging.getLogger(__name__)


@dataclass(frozen=True)
class FaceFollowConfig:
    enabled: bool = True
    update_hz: float = 8
    yaw_joint: str = "head_yaw"
    pitch_joint: str = "head_pitch"
    yaw_sign: int = 1
    pitch_sign: int = 1
    yaw_gain_deg: float = 25
    pitch_gain_deg: float = 18
    yaw_max_step_deg: float = 8
    pitch_max_step_deg: float = 5
    yaw_speed_deg_s: float = 50
    pitch_speed_deg_s: float = 30
    dead_zone_enter_x: float = .06
    dead_zone_exit_x: float = .10
    dead_zone_enter_y: float = .08
    dead_zone_exit_y: float = .13
    dead_zone_x: float | None = None
    dead_zone_y: float | None = None
    command_smoothing_alpha: float = .45
    command_epsilon_deg: float = .5
    lost_hold_seconds: float = 1
    return_home_seconds: float = 5
    home_yaw_deg: float = 0
    home_pitch_deg: float = 0
    return_home_speed_deg_s: float = 30

    def __post_init__(self):
        positive = (
            self.update_hz, self.yaw_gain_deg, self.pitch_gain_deg,
            self.yaw_max_step_deg, self.pitch_max_step_deg,
            self.yaw_speed_deg_s, self.pitch_speed_deg_s,
            self.command_smoothing_alpha, self.command_epsilon_deg,
            self.return_home_seconds, self.return_home_speed_deg_s,
        )
        if any(value <= 0 for value in positive):
            raise ValueError("Face-follow rates, gains and speeds must be positive")
        if not .1 <= self.update_hz <= 120:
            raise ValueError("update_hz must be in [0.1, 120]")
        if self.yaw_sign not in (-1, 1) or self.pitch_sign not in (-1, 1):
            raise ValueError("Face-follow axis signs must be -1 or 1")
        if not 0 < self.command_smoothing_alpha <= 1:
            raise ValueError("command_smoothing_alpha must be in (0, 1]")
        for enter, exit_ in (
            (self.dead_zone_enter_x, self.dead_zone_exit_x),
            (self.dead_zone_enter_y, self.dead_zone_exit_y),
        ):
            if not 0 <= enter < exit_ < .5:
                raise ValueError("Dead-zone enter must be smaller than exit")
        for value in (self.dead_zone_x, self.dead_zone_y):
            if value is not None and not 0 <= value < .5:
                raise ValueError("Direct dead zones must be in [0, 0.5)")
        if self.lost_hold_seconds < 0 or self.return_home_seconds <= self.lost_hold_seconds:
            raise ValueError("return_home_seconds must exceed lost_hold_seconds")

    @classmethod
    def from_yaml(cls, path=None):
        path = path or config_path("intelligence/behavior", "face_follow.yaml")
        _, data = config_values(path)
        return cls(**data)


class FaceFollow(Capability):
    """Owns no hardware; sends bounded head targets through an existing Motion."""

    def __init__(self, perception, motion, config=None, *, event_bus=None,
                 stream_health=None):
        super().__init__()
        self._stream_health = stream_health
        self.perception = perception
        self.motion = motion
        self.config = config or FaceFollowConfig.from_yaml()
        self.event_bus = event_bus
        self._events = Events()
        self._subscription = None
        self._thread = None
        self._stop = threading.Event()
        self._observation = None
        self._enabled = bool(self.config.enabled)
        self._pause_reasons = set()
        self._behavior_state = "DISABLED" if not self._enabled else "SEARCHING"
        self._started_at = None
        self._last_seen = None
        self._last_processed_sequence = 0
        self._last_command = None
        self._home_requested = False
        self._axis_active = {"x": False, "y": False}
        self._filtered_delta = {"x": 0.0, "y": 0.0}
        self._joint_limits = {}
        self._log_deadlines = {}

    def start(self):
        with self._guard:
            if self.state == "READY":
                return
            if getattr(self.perception, "state", None) != "READY":
                raise CapabilityError(Code.NOT_READY, "FacePerception must be started first")
            if getattr(self.motion, "state", None) != "READY":
                raise CapabilityError(Code.NOT_READY, "Motion must be started first")
            capabilities = {item.name: item for item in self.motion.get_capabilities()}
            if self.config.yaw_joint not in capabilities and self.config.pitch_joint not in capabilities:
                raise CapabilityError(Code.UNSUPPORTED, "No configured head joints")
            self._joint_limits = capabilities
            self._stop.clear()
            self._started_at = time.monotonic()
            self._last_seen = None
            self._last_processed_sequence = 0
            self._log_deadlines.clear()
            self._subscription = self.perception.subscribe(self._on_observation, capacity=1)
            self.state = "READY"
            self._transition("SEARCHING" if self._enabled else "DISABLED")
            self._thread = threading.Thread(
                target=self._run, daemon=True, name="face-follow"
            )
            self._thread.start()

    def _on_observation(self, observation):
        with self._guard:
            self._observation = observation
            if observation.target is not None:
                self._last_seen = observation.monotonic_time
                self._home_requested = False

    def _transition(self, state):
        if state == self._behavior_state:
            return
        previous, self._behavior_state = self._behavior_state, state
        payload = {"previous": previous, "state": state}
        self._events.publish(payload)
        if self.event_bus is not None:
            self.event_bus.publish(Event(
                "behavior.face_follow.state_changed",
                "intelligence.behavior.face_follow",
                payload,
            ))

    def enable(self):
        with self._guard:
            self._enabled = True
            self._home_requested = False
            if not self._pause_reasons:
                self._transition("SEARCHING")

    def disable(self):
        with self._guard:
            self._enabled = False
            self._axis_active = {"x": False, "y": False}
            self._transition("DISABLED")

    def pause(self, reason="application"):
        reason = str(reason).strip()
        if not reason:
            raise ValueError("Pause reason must not be empty")
        with self._guard:
            self._pause_reasons.add(reason)
            self._transition("PAUSED")

    def resume(self, reason="application"):
        with self._guard:
            self._pause_reasons.discard(str(reason).strip())
            if not self._pause_reasons:
                if self._stream_health:
                    self._reset_stream(time.monotonic())
                self._transition("SEARCHING" if self._enabled else "DISABLED")

    def configure(self, config):
        with self._guard:
            if (config.yaw_joint, config.pitch_joint) != (self.config.yaw_joint, self.config.pitch_joint):
                raise ValueError("Re-enable face_follow to reload joint bindings")
            self.config = config
            self._axis_active = {"x": False, "y": False}
            self._filtered_delta = {"x": 0., "y": 0.}

    def _run(self):
        while not self._stop.wait(1.0 / self.config.update_hz):
            try:
                self._step(time.monotonic())
            except Exception as exc:
                self.last_error = str(exc)
                self._log_throttled(
                    "control_step", logging.ERROR,
                    "Face-follow control step failed", exc_info=True,
                )

    def _log_throttled(self, key, level, message, *args, interval=5.0,
                       exc_info=False):
        """Log a repeating condition at most once per interval."""
        now = time.monotonic()
        if now < self._log_deadlines.get(key, 0.0):
            log.debug(message, *args, exc_info=exc_info)
            return
        self._log_deadlines[key] = now + interval
        log.log(level, message, *args, exc_info=exc_info)

    def _axis_error(self, value, axis):
        direct = getattr(self.config, f"dead_zone_{axis}")
        if direct is not None:
            active = abs(value) >= direct
            self._axis_active[axis] = active
            return value if active else 0.0
        enter = getattr(self.config, f"dead_zone_enter_{axis}")
        exit_ = getattr(self.config, f"dead_zone_exit_{axis}")
        active = self._axis_active[axis]
        if active and abs(value) <= enter:
            active = False
        elif not active and abs(value) >= exit_:
            active = True
        self._axis_active[axis] = active
        return value if active else 0.0

    def _positions(self):
        return {item.name: item for item in self.motion.get_status()
                if item.position_valid}

    @staticmethod
    def _clamp(value, lower, upper):
        return min(max(value, lower), upper)

    def _target(self, name, current, delta, velocity):
        limits = self._joint_limits[name]
        position = self._clamp(current + delta, limits.min_position, limits.max_position)
        velocity = min(velocity, limits.max_velocity)
        return JointTarget(name, position, velocity)

    def _follow(self, target):
        center_x, center_y = target.center_normalized
        error_x = self._axis_error(center_x - .5, "x")
        error_y = self._axis_error(center_y - .5, "y")
        positions = self._positions()
        commands = []
        alpha = self.config.command_smoothing_alpha
        epsilon = math.radians(self.config.command_epsilon_deg)
        axes = (
            ("x", self.config.yaw_joint, error_x, self.config.yaw_sign,
             self.config.yaw_gain_deg, self.config.yaw_max_step_deg,
             self.config.yaw_speed_deg_s),
            ("y", self.config.pitch_joint, error_y, self.config.pitch_sign,
             self.config.pitch_gain_deg, self.config.pitch_max_step_deg,
             self.config.pitch_speed_deg_s),
        )
        for axis, name, error, sign, gain, max_step, speed in axes:
            status = positions.get(name)
            if status is None or not error or name not in self._joint_limits:
                self._filtered_delta[axis] *= 1 - alpha
                continue
            raw = math.radians(self._clamp(sign * gain * error, -max_step, max_step))
            filtered = alpha * raw + (1 - alpha) * self._filtered_delta[axis]
            self._filtered_delta[axis] = filtered
            if abs(filtered) >= epsilon:
                commands.append(self._target(
                    name, status.position, filtered, math.radians(speed)
                ))
        if commands:
            self.motion.set_positions(commands)
            self._last_command = time.monotonic()

    def _return_home(self):
        positions = self._positions()
        commands = []
        for name, home in (
            (self.config.yaw_joint, self.config.home_yaw_deg),
            (self.config.pitch_joint, self.config.home_pitch_deg),
        ):
            status = positions.get(name)
            if status is None or name not in self._joint_limits:
                continue
            target = math.radians(home)
            if abs(target - status.position) < math.radians(self.config.command_epsilon_deg):
                continue
            limits = self._joint_limits[name]
            commands.append(JointTarget(
                name,
                self._clamp(target, limits.min_position, limits.max_position),
                min(math.radians(self.config.return_home_speed_deg_s),
                    limits.max_velocity),
            ))
        if commands:
            self.motion.set_positions(commands)
            self._last_command = time.monotonic()
        self._home_requested = True

    def _reset_stream(self, now):
        self._started_at = now
        self._observation = self._last_seen = None
        self._last_processed_sequence = None
        self._home_requested = False
        self._filtered_delta = {"x": 0., "y": 0.}
        self._axis_active = {"x": False, "y": False}

    def _step(self, now):
        with self._guard:
            if self.state != "READY" or not self._enabled:
                return
            if self._pause_reasons:
                self._transition("PAUSED")
                return
            if self._stream_health:
                problem = self._stream_health(now)
                if problem:
                    self._reset_stream(now)
                    self.last_error = "" if problem in ("MANUAL_OVERRIDE", "SOUND_TURN") else problem
                    self._transition(problem if not self.last_error else "WAITING_DATA")
                    return
                if self._behavior_state in ("MANUAL_OVERRIDE", "SOUND_TURN", "WAITING_DATA"):
                    self.last_error = ""
                    self._started_at = now
                if self._observation is None:
                    self._transition("SEARCHING")
                    return
            observation = self._observation
            target = observation.target if observation else None
            target_fresh = bool(
                target and now - observation.monotonic_time <= self.config.lost_hold_seconds
            )
            if target_fresh:
                self._transition("TRACKING")
                if observation.frame_sequence == self._last_processed_sequence:
                    return
                self._last_processed_sequence = observation.frame_sequence
                try:
                    self._follow(target)
                    self.last_error = ""
                except CapabilityError as exc:
                    if exc.code not in (Code.BUSY, Code.NOT_READY, Code.DEVICE_ERROR):
                        raise
                    self.last_error = str(exc)
                    self._log_throttled(
                        "command_deferred", logging.WARNING,
                        "Face-follow command deferred: %s", exc,
                    )
                return
            reference = self._last_seen if self._last_seen is not None else self._started_at
            age = now - reference
            self._axis_active = {"x": False, "y": False}
            if age < self.config.lost_hold_seconds:
                self._transition("HOLDING")
            elif age < self.config.return_home_seconds:
                self._transition("SEARCHING")
            elif not self._home_requested:
                self._transition("RETURNING_HOME")
                try:
                    self._return_home()
                except CapabilityError as exc:
                    if exc.code not in (Code.BUSY, Code.NOT_READY, Code.DEVICE_ERROR):
                        raise
                    self.last_error = str(exc)
                    self._log_throttled(
                        "home_deferred", logging.WARNING,
                        "Face-follow home deferred: %s", exc,
                    )
            else:
                self._transition("SEARCHING")

    def get_status(self):
        with self._guard:
            now = time.monotonic()
            target = self._observation.target if self._observation else None
            return FaceFollowStatus(
                self._behavior_state,
                self._enabled,
                bool(self._pause_reasons),
                target.track_id if target else None,
                now - self._last_seen if self._last_seen is not None else None,
                self._last_command,
                self.last_error,
            )

    def subscribe_status(self, callback, capacity=1):
        return self._events.subscribe(callback, capacity)

    def close(self):
        with self._guard:
            if self.state == "STOPPED":
                return
            self.state = "STOPPING"
            self._stop.set()
            thread = self._thread
            subscription, self._subscription = self._subscription, None
        if subscription:
            subscription.close()
        if thread:
            thread.join(2)
        self._events.close()
        with self._guard:
            self._thread = None
            self.state = "STOPPED"
            self._transition("DISABLED")

    stop = close

