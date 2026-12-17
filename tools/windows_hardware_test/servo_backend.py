from __future__ import annotations

import threading
import time

from serial import Serial
from serial.tools import list_ports

try:
    from acir_robot_xss.capabilities.motion.drivers.servo.uservo import UartServoManager
except ModuleNotFoundError:  # Source-tree execution before editable install.
    from src.capabilities.motion.drivers.servo.uservo import UartServoManager

from .config import Joint


def serial_ports() -> list[dict[str, object]]:
    result = []
    for port in list_ports.comports():
        result.append({
            "device": port.device,
            "description": port.description or "串口设备",
            "vid": port.vid,
            "pid": port.pid,
            "serial_number": port.serial_number or "",
        })
    return sorted(result, key=lambda item: str(item["device"]))


class ServoTester:
    """Small-step, operator-controlled FashionStar servo test backend."""

    def __init__(self):
        self.serial: Serial | None = None
        self.manager: UartServoManager | None = None
        self._lock = threading.RLock()
        self._origins: dict[str, float] = {}
        self._positions: dict[str, float] = {}

    @property
    def connected(self) -> bool:
        return bool(self.serial and self.serial.is_open and self.manager)

    def connect(self, port: str, baudrate: int) -> None:
        self.close()
        serial = Serial(
            port,
            baudrate,
            timeout=.08,
            write_timeout=.3,
        )
        try:
            serial.reset_input_buffer()
            serial.reset_output_buffer()
            manager = UartServoManager(serial, is_scan_servo=False)
        except Exception:
            serial.close()
            raise
        self.serial, self.manager = serial, manager
        self._origins.clear()
        self._positions.clear()

    def close(self) -> None:
        with self._lock:
            try:
                if self.serial and self.serial.is_open:
                    self.serial.close()
            finally:
                self.serial = self.manager = None
                self._origins.clear()
                self._positions.clear()

    def _require(self) -> UartServoManager:
        if not self.connected or self.manager is None:
            raise RuntimeError("请先连接舵机串口")
        return self.manager

    def ping(self, joint: Joint) -> bool:
        with self._lock:
            return bool(self._require().ping(joint.servo_id))

    def read_logical_angle(self, joint: Joint) -> float:
        with self._lock:
            manager = self._require()
            if joint.servo_id not in manager.servos and not manager.ping(joint.servo_id):
                raise RuntimeError(f"舵机ID {joint.servo_id} 无响应")
            actual = manager.query_servo_angle(joint.servo_id, fresh=True)
            if actual is None:
                raise RuntimeError(f"读取舵机ID {joint.servo_id} 角度失败")
            logical = float(actual) * joint.direction
            self._positions[joint.name] = logical
            return logical

    def move_relative(self, joint: Joint, delta_deg: float, velocity_deg_s: float) -> tuple[float, float]:
        with self._lock:
            manager = self._require()
            current = self._positions.get(joint.name)
            if current is None:
                # ping() already requests an angle and leaves it in the SDK
                # cache.  Reuse that value; movement itself must not issue a
                # fresh position query.
                servo = manager.servos.get(joint.servo_id)
                cached = None if servo is None else servo.angle
                if cached is None:
                    raise RuntimeError("没有缓存角度，请先连接并检测舵机")
                current = float(cached) * joint.direction
                self._positions[joint.name] = current
            self._origins.setdefault(joint.name, current)
            target = current + delta_deg
            self._send_target(joint, target, velocity_deg_s)
            return current, target

    @staticmethod
    def _check_target(joint: Joint, target: float) -> None:
        if not joint.min_deg <= target <= joint.max_deg:
            raise ValueError(
                f"目标 {target:.1f}° 超出 {joint.label} 限位 [{joint.min_deg:.1f}, {joint.max_deg:.1f}]°"
            )

    def _send_target(self, joint: Joint, target: float, velocity_deg_s: float) -> None:
        self._check_target(joint, target)
        accepted = self._require().set_servo_angle(
            joint.servo_id, target * joint.direction, velocity=velocity_deg_s
        )
        if accepted is False:
            raise RuntimeError("舵机拒绝运动指令")
        self._positions[joint.name] = target

    def move_to(self, joint: Joint, target: float, velocity_deg_s: float) -> float:
        """Send an absolute logical target without reading position feedback."""
        with self._lock:
            current = self._positions.get(joint.name)
            if current is None or velocity_deg_s <= 0:
                raise RuntimeError("请先检测舵机并设置有效速度")
            self._send_target(joint, target, velocity_deg_s)
        # Wait only for the estimated travel time so the next test command is
        # not sent immediately.  This deliberately does not query or verify
        # the physical angle.
        time.sleep(abs(target - current) / velocity_deg_s)
        return target

    def test_directions(self, joint: Joint, velocity_deg_s: float) -> tuple[float, ...]:
        if velocity_deg_s <= 0:
            raise RuntimeError("运动速度必须大于零")
        targets = (0.0, 15.0, 0.0)
        for target in targets:
            self._check_target(joint, target)
        for target in targets:
            self.move_to(joint, target, velocity_deg_s)
            if target == 15.0:
                time.sleep(1.0)
        return targets

    def return_to_start(self, joint: Joint, velocity_deg_s: float) -> float:
        with self._lock:
            if joint.name not in self._origins:
                raise RuntimeError("该关节尚未记录测试前位置")
            target = self._origins[joint.name]
            self._require().set_servo_angle(
                joint.servo_id, target * joint.direction, velocity=velocity_deg_s
            )
            self._positions[joint.name] = target
            return target

    def release(self, joint: Joint) -> dict:
        with self._lock:
            return self._require().release_torque(joint.servo_id)

    def set_origin(self, joint: Joint) -> dict[str, object]:
        """Persist the servo's current physical position as its new zero.

        This intentionally performs a read-before/write/read-after sequence.
        The origin command changes non-volatile servo state, so callers must
        provide their own explicit operator confirmation before invoking it.
        """
        with self._lock:
            manager = self._require()
            if joint.servo_id not in manager.servos and not manager.ping(joint.servo_id):
                raise RuntimeError(f"舵机ID {joint.servo_id} 无响应，未发送零位指令")
            before = manager.query_servo_angle(joint.servo_id, fresh=True)
            if before is None:
                raise RuntimeError(f"舵机ID {joint.servo_id} 预检失败，未发送零位指令")
            manager.set_origin_point(joint.servo_id)
            time.sleep(.08)
            after = manager.query_servo_angle(joint.servo_id, fresh=True)
            verified = after is not None and abs(float(after)) <= 1.0
            self._origins.pop(joint.name, None)
            if after is not None:
                self._positions[joint.name] = float(after) * joint.direction
            else:
                self._positions.pop(joint.name, None)
            return {
                "servo_id": joint.servo_id,
                "before_deg": float(before),
                "after_deg": None if after is None else float(after),
                "zero_verified": verified,
            }

