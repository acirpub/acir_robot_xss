from dataclasses import dataclass, field
import math
import logging
import threading
import time
from .._support import Capability, Events, Task, config_path, config_values, positive
from ..types import CapabilityError, Code, Result
from .types import JointCapability, JointStatus, JointTarget

JOINTS = {"head_yaw", "head_pitch", "left_arm_swing", "right_arm_swing",
          "left_arm_point", "right_arm_point"}
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class JointConfig:
    name: str
    servo_id: int
    min_position: float
    max_position: float
    max_velocity: float
    direction: int = 1
    stop_mode: str = "hold"
    tolerance: float = math.radians(1.5)
    home_position: float = 0

    def __post_init__(self):
        if self.name not in JOINTS or type(self.servo_id) is not int or not 0 <= self.servo_id <= 254:
            raise ValueError("Invalid joint name or individual servo ID")
        if self.direction not in (-1, 1) or self.stop_mode not in {"hold", "release"}:
            raise ValueError("Invalid direction/stop policy")
        if not all(math.isfinite(v) for v in (self.min_position, self.max_position, self.home_position)) or not -math.pi <= self.min_position <= self.home_position <= self.max_position <= math.pi:
            raise ValueError("Single-turn joint limits must be finite and within [-pi,pi]")
        positive(self.max_velocity, "max_velocity"); positive(self.tolerance, "tolerance")
        if self.max_velocity > math.radians(750):
            raise ValueError("Servo velocity exceeds protocol limit")


@dataclass(frozen=True)
class MotionConfig:
    joints: tuple[JointConfig, ...] = field(default_factory=tuple)
    port: str = "auto"
    baudrate: int = 115200
    usb_vid: int = 0x1a86
    usb_pid: int = 0x7523
    usb_serial: str = ""
    poll_interval: float = .1
    feedback_max_age: float = 1
    require_stop_ack: bool = True
    arrival_policy: str = "strict"
    settle_delta: float = math.radians(.2)
    preflight_read_attempts: int = 3
    preflight_retry_delay: float = .03

    def __post_init__(self):
        object.__setattr__(self, "joints", tuple(self.joints))
        if len({j.name for j in self.joints}) != len(self.joints) or len({j.servo_id for j in self.joints}) != len(self.joints):
            raise ValueError("Duplicate joint name or servo ID")
        positive(self.poll_interval, "poll_interval"); positive(self.feedback_max_age, "feedback_max_age")
        positive(self.settle_delta, "settle_delta")
        positive(self.preflight_retry_delay, "preflight_retry_delay", allow_zero=True)
        if type(self.preflight_read_attempts) is not int or not 1 <= self.preflight_read_attempts <= 10:
            raise ValueError("preflight_read_attempts must be an integer from 1 to 10")
        if not self.port or self.baudrate <= 0:
            raise ValueError("Invalid serial configuration")
        if type(self.require_stop_ack) is not bool:
            raise ValueError("require_stop_ack must be bool")
        if self.arrival_policy not in {"strict", "warn"}:
            raise ValueError("arrival_policy must be strict or warn")

    @classmethod
    def from_yaml(cls, path):
        _, data = config_values(path)
        data = dict(data)
        if "settle_delta_deg" in data:
            if "settle_delta" in data:
                raise ValueError("Use only settle_delta_deg or settle_delta")
            data["settle_delta"] = math.radians(float(data.pop("settle_delta_deg")))
        degree_fields = {
            "min_position_deg": "min_position",
            "max_position_deg": "max_position",
            "home_position_deg": "home_position",
            "max_velocity_deg_s": "max_velocity",
            "tolerance_deg": "tolerance",
        }
        joints = []
        for source in data.get("joints", []):
            joint = dict(source)
            for degree_name, internal_name in degree_fields.items():
                if degree_name not in joint:
                    continue
                if internal_name in joint:
                    raise ValueError(f"Use only {degree_name} or {internal_name}")
                joint[internal_name] = math.radians(float(joint.pop(degree_name)))
            joints.append(JointConfig(**joint))
        data["joints"] = tuple(joints)
        return cls(**data)


class Motion(Capability):
    def __init__(self, config=None, *, bus_factory=None):
        super().__init__()
        self.config = config or MotionConfig.from_yaml(config_path("motion"))
        self._joints = {j.name: j for j in self.config.joints}
        self._bus_factory = bus_factory
        self._bus = None
        self._poll_stop = threading.Event()
        self._thread = None
        self._records = {}
        self._positions = {}
        self._owners = {}          # Native collision protection, NOT application priority.
        self._tasks = {}
        self._faults = {}
        self._stop_results = {}
        self._events = Events()

    def start(self):
        with self._guard:
            if self.state == "READY":
                return
            if self._bus is not None:
                raise CapabilityError(Code.BUSY, "Close previous motion backend first")
            self.state = "STARTING"
            try:
                if self._joints:
                    if self._bus_factory is None:
                        from .drivers.servo.bus import FashionStarBus
                        self._bus = FashionStarBus(self.config)
                    else:
                        self._bus = self._bus_factory(self.config)
                    self._bus.open()
                self._records.clear(); self._positions.clear(); self._faults.clear()
                self._poll_stop.clear()
                self.state = "READY"
                self._thread = threading.Thread(target=self._poll, daemon=True, name="motion-feedback")
                self._thread.start()
            except Exception as exc:
                self.state, self.last_error = "ERROR", str(exc)
                if self._bus:
                    self._bus.close(); self._bus = None
                raise

    def _read(self, name):
        joint = self._joints[name]
        raw = self._bus.read(joint.servo_id)
        if raw is None or not math.isfinite(raw):
            raise CapabilityError(Code.DEVICE_ERROR, f"No fresh feedback: {name}")
        position = raw * joint.direction
        self._positions[name] = (position, time.monotonic(), time.time())
        return position

    def _preflight_read(self, name):
        """Require fresh feedback, tolerating only a small bounded number of missed UART replies."""
        last_error = None
        for attempt in range(self.config.preflight_read_attempts):
            try:
                return self._read(name)
            except Exception as exc:
                last_error = exc
                if attempt + 1 < self.config.preflight_read_attempts and self.config.preflight_retry_delay:
                    time.sleep(self.config.preflight_retry_delay)
        raise last_error

    def _validate(self, targets, *, preflight=True):
        self._require_ready()
        targets = tuple(targets)
        names = [t.name for t in targets]
        if not names or len(set(names)) != len(names):
            raise CapabilityError(Code.INVALID_ARGUMENT, "Targets must be nonempty and unique")
        for target in targets:
            if target.name not in self._joints:
                raise CapabilityError(Code.UNSUPPORTED, f"Joint not configured: {target.name}")
            joint = self._joints[target.name]
            if not math.isfinite(target.position):
                raise CapabilityError(Code.INVALID_ARGUMENT, "Non-finite position")
            positive(target.velocity, "velocity")
            if not joint.min_position <= target.position <= joint.max_position or not math.radians(1) <= target.velocity <= joint.max_velocity:
                raise CapabilityError(Code.OUT_OF_RANGE, f"Position/velocity out of bounds: {target.name}")
            if target.name in self._owners or target.name in self._faults:
                raise CapabilityError(Code.BUSY, f"Joint busy/faulted: {target.name}")
        if preflight:
            for target in targets:
                self._preflight_read(target.name)  # Preflight ALL targets before any write.
        else:
            now = time.monotonic()
            for target in targets:
                cached = self._positions.get(target.name)
                if cached is None or now - cached[1] > self.config.feedback_max_age:
                    raise CapabilityError(
                        Code.DEVICE_ERROR,
                        f"No fresh cached feedback: {target.name}",
                    )
        return targets

    def _apply_stop(self, name):
        result = self._bus.stop(self._joints[name].servo_id, self._joints[name].stop_mode)
        if isinstance(result, dict):
            self._stop_results[name] = result
            if result.get("status") != "confirmed_success":
                if result.get("status") != "sent_unconfirmed" or self.config.require_stop_ack:
                    raise OSError(f"Stop not confirmed: {result}")
        return result

    def _stop_names(self, names):
        errors = []
        for name in names:
            try:
                self._apply_stop(name)
                self._records.pop(name, None)
            except Exception as exc:
                self._faults[name] = str(exc)
                errors.append(f"{name}: {exc}")
        if errors:
            raise CapabilityError(Code.DEVICE_ERROR, "Stop failed: " + "; ".join(errors))

    def _submit(self, targets):
        try:
            for target in targets:
                joint = self._joints[target.name]
                self._bus.move(joint.servo_id, target.position * joint.direction, target.velocity)
                self._records[target.name] = dict(target=target.position, hits=0, done=False, error="", previous=None)
                log.debug("[MOTION_COMMAND] joint=%s target_deg=%.3f velocity_deg_s=%.3f",
                          target.name, math.degrees(target.position), math.degrees(target.velocity))
        except Exception:
            self._stop_names([t.name for t in targets])
            raise

    def set_positions(self, targets):
        with self._guard:
            targets = self._validate(targets)
            self._submit(targets)
        return Result()

    def set_stream_positions(self, targets):
        """Send bounded real-time targets using the feedback poller's cache.

        This path is intended for high-rate controllers such as face following.
        It retains joint, limit, velocity, owner, fault and feedback-freshness
        checks, but avoids a synchronous UART read before every command.
        """
        with self._guard:
            targets = self._validate(targets, preflight=False)
            self._submit(targets)
        return Result()

    def move(self, targets, timeout=10):
        timeout = positive(timeout, "timeout")
        with self._guard:
            targets = self._validate(targets)
            task = Task()
            names = [t.name for t in targets]
            self._submit(targets)
            for name in names:
                self._owners[name] = task.id
            self._tasks[task.id] = (task, names)
            deadline = time.monotonic() + timeout

        def run(task):
            result = Result()
            stop_unverified = False
            next_log = 0.
            try:
                while True:
                    with self._guard:
                        diagnostics = {n: dict(target=self._records[n]["target"] if n in self._records else None,
                            actual=self._positions[n][0] if n in self._positions else None,
                            feedback_age=time.monotonic()-self._positions[n][1] if n in self._positions else None,
                            settled_hits=self._records[n]["hits"] if n in self._records else 0) for n in names}
                        if time.monotonic() >= next_log:
                            log.debug("[MOTION_PROGRESS] task=%s joints=%s", task.id, diagnostics)
                            next_log = time.monotonic()+.5
                        if task.cancelled.is_set():
                            result = Result(Code.CANCELLED, "Motion cancelled", diagnostics); break
                        if time.monotonic() >= deadline:
                            if self.config.arrival_policy == "warn":
                                stop_unverified = True
                                result = Result(
                                    Code.OK,
                                    "Command sent; position not verified within deadline",
                                    diagnostics,
                                )
                                log.warning("[MOTION_POSITION_UNVERIFIED] task=%s joints=%s", task.id, diagnostics)
                            else:
                                result = Result(Code.TIMEOUT, "Position not verified and settled before deadline", diagnostics)
                                log.error("[MOTION_TIMEOUT] task=%s joints=%s",task.id,diagnostics)
                            break
                        records = [self._records.get(n) for n in names]
                        errors = [f"{n}: {self._faults[n]}" for n in names if n in self._faults]
                        if errors:
                            result = Result(Code.DEVICE_ERROR, "; ".join(errors), diagnostics); break
                        task.feedback = tuple(s for s in self.get_status() if s.name in names)
                        if all(r and r["done"] for r in records):
                            stop_results = {n: self._stop_results.get(n) for n in names}
                            uncertain = [n for n, r in stop_results.items() if isinstance(r, dict) and r.get("status") == "sent_unconfirmed"]
                            result = Result(Code.OK, "Position verified; stop policy command sent, ACK NOT confirmed: " + ", ".join(uncertain) if uncertain else "Position verified", stop_results)
                            break
                    task.cancelled.wait(.02)
            finally:
                with self._guard:
                    try:
                        if result.code != Code.OK or stop_unverified:
                            self._stop_names(names)
                    finally:
                        for name in names:
                            self._owners.pop(name, None)
                        self._tasks.pop(task.id, None)
            return result
        return task.launch(run)

    def _poll(self):
        while not self._poll_stop.is_set():
            with self._guard:
                for name in self._joints:
                    try:
                        position = self._read(name)
                    except Exception as exc:
                        self.last_error = str(exc)
                        # UART replies can occasionally be missed. Keep the
                        # last measured value while it is still fresh instead
                        # of permanently faulting a moving joint on one poll.
                        cached = self._positions.get(name)
                        if cached and time.monotonic() - cached[1] <= self.config.feedback_max_age:
                            continue
                        self._positions.pop(name, None)
                        if name in self._records and not self._records[name]["done"]:
                            self._faults[name] = str(exc)
                            try:
                                self._stop_names([name])
                            except Exception:
                                pass
                        continue
                    try:
                        record = self._records.get(name)
                        if record and not record["done"] and name not in self._faults:
                            previous = record["previous"]
                            settled = previous is not None and abs(position-previous) <= self.config.settle_delta
                            record["previous"] = position
                            # Crossing the tolerance while still moving is not
                            # completion: STOP/HOLD would arrest the servo early.
                            record["hits"] = record["hits"] + 1 if settled and abs(position - record["target"]) <= self._joints[name].tolerance else 0
                            if record["hits"] >= 2:
                                self._apply_stop(name)
                                record["done"] = True
                                log.debug("[MOTION_REACHED] joint=%s actual_deg=%.3f target_deg=%.3f stop=%s",
                                          name, math.degrees(position),
                                          math.degrees(record["target"]),
                                          self._stop_results.get(name))
                    except Exception as exc:
                        # Processing/stop failures are not transient reads and
                        # must retain the original fail-closed behavior.
                        self.last_error = str(exc)
                        self._positions.pop(name, None)
                        if name in self._records and not self._records[name]["done"]:
                            self._faults[name] = str(exc)
                            try:
                                self._stop_names([name])
                            except Exception:
                                pass
                status = self.get_status()
            self._events.publish(status)
            self._poll_stop.wait(self.config.poll_interval)

    def stop(self, joints):
        names = tuple(joints)
        if not names or len(set(names)) != len(names) or any(n not in self._joints for n in names):
            raise CapabilityError(Code.INVALID_ARGUMENT, "Specify unique configured joints")
        with self._guard:
            self._require_ready()
            tasks = [(t, ns) for t, ns in self._tasks.values() if set(ns).intersection(names)]
            for task, _ in tasks:
                task.cancel()
            task_names = {n for _, ns in tasks for n in ns}
            self._stop_names(set(names) - task_names)
        for task, _ in tasks:
            result = task.wait(5)
            if result.code not in (Code.CANCELLED, Code.OK):
                return result
        results = {n: self._stop_results.get(n) for n in set(names) | task_names}
        uncertain = [n for n, r in results.items() if isinstance(r, dict) and r.get("status") == "sent_unconfirmed"]
        return Result(Code.OK, "Stop command sent; hardware stop/lock mode NOT confirmed: " + ", ".join(uncertain) if uncertain else "Stop confirmed", results)

    def get_status(self):
        with self._guard:
            now = time.monotonic()
            output = []
            for name in self._joints:
                value = self._positions.get(name)
                valid = bool(value and now - value[1] <= self.config.feedback_max_age and self.state == "READY")
                record = self._records.get(name)
                state = "ERROR" if name in self._faults else "OFFLINE" if not valid else "MOVING" if record and not record["done"] else "IDLE"
                output.append(JointStatus(name, value[0] if valid else math.nan,
                                          record["target"] if record else math.nan, state, valid,
                                          value[2] if value else 0))
            return tuple(output)

    def get_capabilities(self):
        return tuple(JointCapability(j.name, j.min_position, j.max_position, j.max_velocity) for j in self._joints.values())

    def subscribe_status(self, callback):
        return self._events.subscribe(callback)

    def close(self):
        with self._guard:
            if self.state == "STOPPED":
                return
            self.state = "STOPPING"
            tasks = [t for t, _ in self._tasks.values()]
            for task in tasks:
                task.cancel()
        for task in tasks:
            task.wait(5)
        self._poll_stop.set()
        if self._thread:
            self._thread.join(5)
            if self._thread.is_alive():
                self.state = "ERROR"
                raise CapabilityError(Code.TIMEOUT, "Motion poll worker still alive; bus retained")
        with self._guard:
            error = None
            if self._bus:
                try:
                    # Read-only startup/inspection must not release untouched
                    # limbs. Stop only commands this instance actually owns.
                    self._stop_names([name for name, record in self._records.items() if not record["done"]])
                except Exception as exc:
                    error = exc
                self._bus.close(); self._bus = None
            self.state = "STOPPED"
        self._events.close()
        if error:
            raise error
