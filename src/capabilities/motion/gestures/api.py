from dataclasses import dataclass, fields
import logging
import math
from pathlib import Path
import time

from ..._support import config_path, config_values
from ...types import CapabilityError, Code, Result
from ..types import JointTarget
from .policy import GesturePolicy

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class GestureConfig:
    nod_angle_deg: float = 10
    nod_speed_deg_s: float = 30
    nod_cooldown_seconds: float = 30
    nod_safety_margin_deg: float = 2
    nod_min_angle_deg: float = .5
    nod_direction: int = 1
    nod_outbound_pause_seconds: float = .3
    nod_end_pause_seconds: float = .5
    shake_angle_deg: float = 30
    shake_speed_deg_s: float = 68.75
    shake_cycles: int = 2
    head_turn_angle_deg: float = 15
    head_turn_speed_deg_s: float = 68.75
    head_turn_right_direction: int = 1
    head_pitch_angle_deg: float = 15
    head_pitch_speed_deg_s: float = 85.94
    wave_center_deg: float = 90
    wave_amplitude_deg: float = 20
    wave_speed_deg_s: float = 171.89
    wave_cycles: int = 3
    arm_motion_angle_deg: float = 45
    point_angle_deg: float = 90
    surprise_angle_deg: float = 40
    arm_speed_deg_s: float = 171.89
    arm_idle_return_seconds: float = 5
    surprise_pause_seconds: float = 2 / 3
    head_reset_speed_deg_s: float = 85.94
    arm_reset_speed_deg_s: float = 171.89
    home_acceptance_deg: float = 3
    home_retry_count: int = 1
    home_retry_pause_seconds: float = .15
    pause_seconds: float = .2
    settle_extra_seconds: float = .6
    min_step_seconds: float = 2
    max_step_seconds: float = 3

    def __post_init__(self):
        numeric = [getattr(self, f.name) for f in fields(self)
                   if f.name not in {"nod_direction", "head_turn_right_direction",
                                     "shake_cycles", "wave_cycles", "home_retry_count"}]
        if not all(isinstance(v, (int, float)) and math.isfinite(v) and v >= 0 for v in numeric):
            raise ValueError("Gesture values must be finite and nonnegative")
        if self.nod_direction not in (-1, 1):
            raise ValueError("nod_direction must be -1 or 1")
        if self.head_turn_right_direction not in (-1, 1):
            raise ValueError("head_turn_right_direction must be -1 or 1")
        if (type(self.shake_cycles) is not int or type(self.wave_cycles) is not int
                or type(self.home_retry_count) is not int):
            raise ValueError("Gesture cycles and home_retry_count must be integers")
        if not 1 <= self.shake_cycles <= 10 or not 1 <= self.wave_cycles <= 10:
            raise ValueError("Gesture cycles must be from 1 to 10")
        if not 0 <= self.home_retry_count <= 3:
            raise ValueError("home_retry_count must be from 0 to 3")
        required = (self.nod_angle_deg, self.nod_speed_deg_s, self.shake_angle_deg,
                    self.shake_speed_deg_s, self.head_turn_angle_deg,
                    self.head_turn_speed_deg_s, self.head_pitch_angle_deg,
                    self.head_pitch_speed_deg_s, self.wave_speed_deg_s,
                    self.arm_speed_deg_s, self.head_reset_speed_deg_s,
                    self.arm_reset_speed_deg_s, self.home_acceptance_deg,
                    self.min_step_seconds,
                    self.max_step_seconds)
        if any(v <= 0 for v in required):
            raise ValueError("Gesture angles, speeds and timeout must be positive")
        if self.min_step_seconds > self.max_step_seconds:
            raise ValueError("min_step_seconds cannot exceed max_step_seconds")

    @classmethod
    def from_yaml(cls, path):
        _, data = config_values(path)
        return cls(**data)


class Gestures:
    """Reusable, bounded preset gestures built only on the public Motion API."""

    REQUIREMENTS = {
        "nod": {"head_pitch"},
        "shake_head": {"head_yaw"},
        "turn_head_left": {"head_yaw"},
        "turn_head_right": {"head_yaw"},
        "head_up": {"head_pitch"},
        "head_down": {"head_pitch"},
        "wave_left_hand": {"left_arm_swing"},
        "wave_right_hand": {"right_arm_swing"},
        "greet": {"right_arm_swing"},
        "surprise": {"left_arm_swing", "right_arm_swing"},
        "move_left_arm": {"left_arm_swing"},
        "move_right_arm": {"right_arm_swing"},
        "point_left": {"left_arm_point"},
        "point_right": {"right_arm_point"},
    }

    def __init__(self, motion, config=None, *, policy=None, clock=time.monotonic, sleep=time.sleep):
        self.motion = motion
        self.config = config or GestureConfig.from_yaml(config_path("motion", "gestures.yaml"))
        # All gesture facades over one Motion instance share one policy, so a
        # second application object cannot bypass gesture exclusion/cooldowns.
        if policy is None and motion is not None:
            policy = getattr(motion, "_gesture_policy", None)
            if policy is None:
                policy = GesturePolicy(clock)
                motion._gesture_policy = policy
        self.policy = policy or GesturePolicy(clock)
        self._clock = clock
        self._sleep = sleep
        self._joints = {j.name: j for j in motion.config.joints} if motion else {}

    @property
    def available(self):
        if not self.motion:
            return {"none"}
        names = set(self._joints)
        output = {name for name, required in self.REQUIREMENTS.items() if required <= names}
        if names:
            output.add("reset")
        return {"none"} | output

    def _status(self, name):
        try:
            status = next(item for item in self.motion.get_status() if item.name == name)
        except StopIteration as exc:
            raise CapabilityError(Code.UNSUPPORTED, f"Joint not configured: {name}") from exc
        if not status.position_valid or status.state in {"ERROR", "OFFLINE"}:
            raise CapabilityError(Code.NOT_READY, f"Joint is not ready: {name} ({status.state})")
        joint = self._joints[name]
        if not joint.min_position <= status.position <= joint.max_position:
            log.error(
                "[GESTURE_START_OUT_OF_RANGE] joint=%s actual_deg=%.3f limits_deg=[%.3f, %.3f]; continuing so recovery can run",
                name,
                math.degrees(status.position),
                math.degrees(joint.min_position),
                math.degrees(joint.max_position),
            )
        return status

    def _speed(self, name, degrees_per_second):
        return min(math.radians(degrees_per_second), self._joints[name].max_velocity)

    def _command(self, positions, speed_deg_s):
        before = {name: self._status(name).position for name in positions}
        result = self._send(positions, speed_deg_s)
        if result.code != Code.OK:
            raise CapabilityError(result.code, result.message)
        travel = max(abs(positions[n] - before[n]) / self._speed(n, speed_deg_s) for n in positions)
        deadline = self._clock() + min(self.config.max_step_seconds,
                                       max(self.config.min_step_seconds,
                                           travel + self.config.settle_extra_seconds))
        stopped = False
        latest = before
        try:
            while self._clock() < deadline:
                current = {item.name: item for item in self.motion.get_status() if item.name in positions}
                if len(current) != len(positions) or any(
                        not item.position_valid or item.state in {"ERROR", "OFFLINE"}
                        for item in current.values()):
                    raise CapabilityError(Code.DEVICE_ERROR, "Gesture feedback became invalid")
                latest = {name: item.position for name, item in current.items()}
                if all(item.state == "IDLE" for item in current.values()):
                    stopped = True
                    return
                self._sleep(.05)
        finally:
            if not stopped:
                stop_result = self.motion.stop(tuple(positions))
                if stop_result.code != Code.OK:
                    raise CapabilityError(stop_result.code, stop_result.message)
        actual = ", ".join(f"{name}={math.degrees(latest[name]):.2f}°" for name in positions)
        target = ", ".join(f"{name}={math.degrees(value):.2f}°" for name, value in positions.items())
        if getattr(self.motion.config, "arrival_policy", "strict") == "warn":
            log.warning("[GESTURE_POSITION_UNVERIFIED] target=%s actual=%s", target, actual)
            return
        raise CapabilityError(Code.TIMEOUT, f"Gesture target not reached before deadline; target {target}; actual {actual}")

    def _send(self, positions, speed_deg_s):
        """Submit without waiting; used only where the legacy gesture streamed targets."""
        targets = [JointTarget(name, position, self._speed(name, speed_deg_s))
                   for name, position in positions.items()]
        return self.motion.set_positions(targets)

    def _send_checked(self, positions, speed_deg_s):
        result = self._send(positions, speed_deg_s)
        if result.code != Code.OK:
            raise CapabilityError(result.code, result.message)

    def _travel_seconds(self, name, start, target, speed_deg_s):
        return abs(target - start) / self._speed(name, speed_deg_s)

    def _clamped_target(self, name, value):
        joint = self._joints[name]
        return min(max(value, joint.min_position), joint.max_position)

    def _home_positions(self, names=None):
        selected = self._joints if names is None else names
        return {
            name: getattr(self._joints[name], "home_position", 0.)
            for name in selected
            if name in self._joints
        }

    def _head_pitch(self, down, angle_deg=None):
        name = "head_pitch"
        base = self._status(name).position
        sign = 1 if down else -1
        angle = self.config.head_pitch_angle_deg if angle_deg is None else angle_deg
        target = self._clamped_target(
            name, base + sign * math.radians(angle),
        )
        if abs(target - base) < math.radians(.5):
            raise CapabilityError(Code.OUT_OF_RANGE, "Insufficient safe room for head pitch")
        self._send_checked({name: target}, self.config.head_pitch_speed_deg_s)
        self._sleep(self.config.pause_seconds)

    def _arm_pose(self, name, angle_deg):
        """Match the old relative arm command and its five-second idle return."""
        base = self._status(name).position
        target = self._clamped_target(name, base + math.radians(angle_deg))
        if abs(target - base) < math.radians(.5):
            raise CapabilityError(Code.OUT_OF_RANGE, f"Insufficient safe room for arm pose: {name}")
        self._send_checked({name: target}, self.config.arm_speed_deg_s)
        self._sleep(self.config.pause_seconds)
        self._sleep(max(0., self.config.arm_idle_return_seconds - self.config.pause_seconds))
        side = name.split("_", 1)[0]
        homes = self._home_positions(
            tuple(joint_name for joint_name in self._joints if joint_name.startswith(f"{side}_arm_"))
        )
        if homes:
            self._send_checked(homes, self.config.arm_reset_speed_deg_s)

    def _nod(self):
        name = "head_pitch"
        base = self._status(name).position
        joint = self._joints[name]
        margin = math.radians(self.config.nod_safety_margin_deg)
        boundary = joint.max_position - margin if self.config.nod_direction > 0 else joint.min_position + margin
        room = (boundary - base) * self.config.nod_direction
        angle = min(math.radians(self.config.nod_angle_deg), max(0., room))
        if angle < math.radians(self.config.nod_min_angle_deg):
            raise CapabilityError(Code.OUT_OF_RANGE, "Insufficient safe room for nod")
        outbound_error = None
        try:
            target = base + self.config.nod_direction * angle
            self._send_checked({name: target}, self.config.nod_speed_deg_s)
            self._sleep(self._travel_seconds(name, base, target, self.config.nod_speed_deg_s))
            self._sleep(self.config.nod_outbound_pause_seconds)
        except Exception as exc:
            outbound_error = exc
            log.warning("[NOD_OUTBOUND_FAILED] baseline_deg=%.2f error=%s",
                        math.degrees(base), exc)
        recovery_error = None
        try:
            self._send_checked({name: base}, self.config.nod_speed_deg_s)
            self._sleep(self._travel_seconds(name, target, base, self.config.nod_speed_deg_s))
        except Exception as exc:
            recovery_error = exc
            home = getattr(joint, "home_position", 0.)
            log.error("[NOD_BASELINE_RECOVERY_FAILED] baseline_deg=%.2f home_deg=%.2f error=%s",
                      math.degrees(base), math.degrees(home), exc)
            try:
                self._send_checked({name: home}, self.config.head_reset_speed_deg_s)
                log.warning("[NOD_HOME_RECOVERY_SUCCEEDED] home_deg=%.2f", math.degrees(home))
            except Exception as home_exc:
                raise CapabilityError(
                    Code.TIMEOUT,
                    f"Nod recovery failed; baseline error: {exc}; home error: {home_exc}",
                ) from home_exc
        if recovery_error is not None:
            raise recovery_error
        if outbound_error is not None:
            raise outbound_error
        self._sleep(self.config.nod_end_pause_seconds)

    def _shake(self):
        name = "head_yaw"
        self._status(name)
        joint = self._joints[name]
        delta = min(math.radians(self.config.shake_angle_deg),
                    joint.max_position, -joint.min_position)
        if delta <= 0:
            raise CapabilityError(Code.OUT_OF_RANGE, "Insufficient safe room for head shake")
        for _ in range(self.config.shake_cycles):
            self._send_checked({name: delta}, self.config.shake_speed_deg_s)
            self._sleep(self.config.pause_seconds)
            self._send_checked({name: -delta}, self.config.shake_speed_deg_s)
            self._sleep(self.config.pause_seconds)
        self._send_checked({name: getattr(joint, "home_position", 0.)}, self.config.shake_speed_deg_s)

    def _turn_head(self, right, angle_deg=None):
        name = "head_yaw"
        base = self._status(name).position
        joint = self._joints[name]
        sign = self.config.head_turn_right_direction if right else -self.config.head_turn_right_direction
        boundary = joint.max_position if sign > 0 else joint.min_position
        room = (boundary - base) * sign
        requested = self.config.head_turn_angle_deg if angle_deg is None else angle_deg
        angle = min(math.radians(requested), max(0., room))
        if angle < math.radians(.5):
            raise CapabilityError(Code.OUT_OF_RANGE, "Insufficient safe room for head turn")
        self._send_checked({name: base + sign * angle}, self.config.head_turn_speed_deg_s)
        self._sleep(self.config.pause_seconds)

    def _wave(self, name):
        self._status(name)
        joint = self._joints[name]
        center = min(max(math.radians(self.config.wave_center_deg), joint.min_position), joint.max_position)
        amplitude = min(math.radians(self.config.wave_amplitude_deg),
                        joint.max_position - center, center - joint.min_position)
        if amplitude <= 0:
            raise CapabilityError(Code.OUT_OF_RANGE, f"Insufficient safe room for wave: {name}")
        self._send_checked({name: center}, self.config.wave_speed_deg_s)
        for _ in range(self.config.wave_cycles):
            self._send_checked({name: center - amplitude}, self.config.wave_speed_deg_s)
            self._sleep(self.config.pause_seconds)
            self._send_checked({name: center + amplitude}, self.config.wave_speed_deg_s)
            self._sleep(self.config.pause_seconds)
        self._send_checked(
            {name: getattr(joint, "home_position", 0.)}, self.config.wave_speed_deg_s,
        )

    def _surprise(self):
        names = ("left_arm_swing", "right_arm_swing")
        for name in names:
            self._status(name)
        targets = {
            name: self._clamped_target(name, math.radians(self.config.surprise_angle_deg))
            for name in names
        }
        self._send_checked(targets, self.config.arm_speed_deg_s)
        self._sleep(self.config.surprise_pause_seconds)
        homes = self._home_positions()
        if homes:
            self._send_checked(homes, self.config.arm_reset_speed_deg_s)

    def _reset_gesture(self):
        homes = self._home_positions()
        if homes:
            self._send_checked(homes, self.config.arm_reset_speed_deg_s)

    def zero_all(self, head_speed_deg=None, arm_speed_deg=None, *, continue_on_error=False):
        if not self.motion:
            return Result()
        head_speed = self.config.head_reset_speed_deg_s if head_speed_deg is None else head_speed_deg
        arm_speed = self.config.arm_reset_speed_deg_s if arm_speed_deg is None else arm_speed_deg
        succeeded = []
        failures = {}
        for name, joint in self._joints.items():
            try:
                home = getattr(joint, "home_position", 0.)
                if not joint.min_position <= home <= joint.max_position:
                    raise CapabilityError(Code.OUT_OF_RANGE, f"Logical home outside limits: {name}")
                status = self._status(name)
                if abs(status.position - home) <= getattr(joint, "tolerance", math.radians(1.5)):
                    succeeded.append(name)
                    continue
                speed = arm_speed if name.startswith(("left_arm_", "right_arm_")) else head_speed
                last_error = None
                for attempt in range(self.config.home_retry_count + 1):
                    try:
                        self._command({name: home}, speed)
                        last_error = None
                        break
                    except CapabilityError as exc:
                        last_error = exc
                        if exc.code != Code.TIMEOUT:
                            raise
                        current = self._status(name)
                        residual = abs(current.position - home)
                        if attempt < self.config.home_retry_count:
                            log.warning(
                                "[HOME_RETRY] joint=%s attempt=%d actual_deg=%.2f target_deg=%.2f residual_deg=%.2f",
                                name, attempt + 1, math.degrees(current.position), math.degrees(home),
                                math.degrees(residual),
                            )
                            self._sleep(self.config.home_retry_pause_seconds)
                if last_error is not None:
                    current = self._status(name)
                    residual_deg = abs(math.degrees(current.position - home))
                    if residual_deg <= self.config.home_acceptance_deg:
                        log.warning(
                            "[HOME_ACCEPTED_WITH_RESIDUAL] joint=%s actual_deg=%.2f target_deg=%.2f residual_deg=%.2f tolerance_deg=%.2f",
                            name, math.degrees(current.position), math.degrees(home), residual_deg,
                            self.config.home_acceptance_deg,
                        )
                    else:
                        raise last_error
                succeeded.append(name)
            except Exception as exc:
                if not continue_on_error:
                    raise
                code = exc.code if isinstance(exc, CapabilityError) else Code.DEVICE_ERROR
                failures[name] = {"code": int(code), "message": str(exc)}
                log.error(
                    "[HOME_JOINT_FAILED] joint=%s code=%s error=%s; continuing startup initialization",
                    name, code.name, exc,
                )
        data = {"succeeded": tuple(succeeded), "failed": failures}
        if failures:
            return Result(
                Code.DEVICE_ERROR,
                "Some joints failed to reach logical home: " + ", ".join(failures),
                data,
            )
        return Result(data=data)

    def run(self, action, angle_deg=None, *, bypass_cooldown=False):
        if action == "none":
            return Result()
        if action not in self.available:
            raise CapabilityError(Code.UNSUPPORTED, f"Gesture unavailable on this robot: {action}")
        if angle_deg is not None:
            if (not isinstance(angle_deg, (int, float)) or isinstance(angle_deg, bool)
                    or not math.isfinite(angle_deg) or not .5 <= angle_deg <= 180):
                raise CapabilityError(Code.INVALID_ARGUMENT, "Gesture angle must be from 0.5 to 180 degrees")
        cooldown = (self.config.nod_cooldown_seconds
                    if action == "nod" and not bypass_cooldown else 0)
        with self.policy.claim(action, cooldown):
            if action == "nod": self._nod()
            elif action == "shake_head": self._shake()
            elif action == "turn_head_left": self._turn_head(False, angle_deg)
            elif action == "turn_head_right": self._turn_head(True, angle_deg)
            elif action == "head_up": self._head_pitch(False, angle_deg)
            elif action == "head_down": self._head_pitch(True, angle_deg)
            elif action == "wave_left_hand": self._wave("left_arm_swing")
            elif action in {"wave_right_hand", "greet"}: self._wave("right_arm_swing")
            elif action == "surprise": self._surprise()
            elif action == "move_left_arm": self._arm_pose("left_arm_swing", self.config.arm_motion_angle_deg if angle_deg is None else angle_deg)
            elif action == "move_right_arm": self._arm_pose("right_arm_swing", self.config.arm_motion_angle_deg if angle_deg is None else angle_deg)
            elif action == "point_left": self._arm_pose("left_arm_point", self.config.point_angle_deg if angle_deg is None else angle_deg)
            elif action == "point_right": self._arm_pose("right_arm_point", self.config.point_angle_deg if angle_deg is None else angle_deg)
            elif action == "reset": self._reset_gesture()
        return Result()
