import math
import os
from pathlib import Path
import tempfile
from ...._support import DeviceLock
from ....types import CapabilityError, Code


def resolve_port(config):
    if config.port.lower() != "auto":
        return os.path.realpath(config.port) if os.name != "nt" else config.port.upper()
    from serial.tools import list_ports
    candidates = sorted({p.device for p in list_ports.comports()
                         if p.vid == config.usb_vid and p.pid == config.usb_pid
                         and (not config.usb_serial or p.serial_number == config.usb_serial)})
    if len(candidates) != 1:
        raise CapabilityError(Code.DEVICE_ERROR, f"Expected one servo adapter, found {candidates}; configure port/usb_serial")
    return candidates[0]


class FashionStarBus:
    """All access serialized by Motion. Public boundary uses rad and rad/s."""
    def __init__(self, config):
        self.config = config
        self.serial = self.manager = self.lock = None

    def open(self):
        import serial
        from .uservo import UartServoManager
        port = resolve_port(self.config)
        self.lock = DeviceLock("serial:" + (port.upper() if os.name == "nt" else os.path.realpath(port)))
        self.lock.acquire()
        try:
            self.serial = serial.Serial(port, self.config.baudrate, timeout=.05, write_timeout=.2,
                                        **({"exclusive": True} if os.name != "nt" else {}))
            self.manager = UartServoManager(self.serial, is_scan_servo=False)
            self.manager.protocol_audit_path = Path(tempfile.gettempdir()) / "acir_robot_xss_logs" / "servo_protocol.jsonl"
            for joint in self.config.joints:
                # Presence queries only: startup NEVER moves or changes origin.
                if not self.manager.ping(joint.servo_id):
                    raise CapabilityError(Code.DEVICE_ERROR, f"Servo offline: {joint.name}/{joint.servo_id}")
        except Exception:
            self.close()
            raise

    def read(self, servo_id):
        value = self.manager.query_servo_angle(servo_id, fresh=True)
        return None if value is None else math.radians(value)

    def move(self, servo_id, position, velocity):
        if self.manager.set_servo_angle(servo_id, math.degrees(position), velocity=math.degrees(velocity)) is False:
            raise OSError(f"Servo command rejected: {servo_id}")

    def stop(self, servo_id, mode):
        method = self.manager.hold_position if mode == "hold" else self.manager.release_torque
        result = method(servo_id)
        if result["status"] not in {"confirmed_success", "sent_unconfirmed"}:
            raise OSError(f"Stop not confirmed for {servo_id}: {result}")
        return result

    def close(self):
        if self.serial:
            self.serial.close(); self.serial = None
        if self.lock:
            self.lock.release(); self.lock = None
        self.manager = None
