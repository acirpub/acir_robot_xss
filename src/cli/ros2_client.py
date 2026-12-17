import json
import math
import time

import numpy as np

from ..capabilities.input import InputEvent
from ..capabilities.motion import JointStatus
from ..capabilities.types import Code, Result
from ..capabilities.vision import VisionFrame
from .client import RobotClient
from .errors import CliError
from .ros2_runtime import Ros2Runtime


def _seconds(stamp):
    return float(stamp.sec) + float(stamp.nanosec) / 1_000_000_000.0


class Ros2Client(RobotClient):
    """RobotClient implementation backed by persistent ROS 2 capability nodes."""

    def __init__(self, config):
        self.runtime = Ros2Runtime(config.connect_timeout, config.command_timeout)
        self.command_timeout = config.command_timeout

        try:
            from acir_robot_xss_interfaces import action, msg, srv
            from diagnostic_msgs.msg import DiagnosticArray
            from rclpy.qos import qos_profile_sensor_data
            from sensor_msgs.msg import Image, JointState
        except (ImportError, OSError) as exc:
            self.runtime.close()
            raise CliError(
                "SERVICE_UNAVAILABLE",
                "Generated ROS 2 interfaces are unavailable. Source ros2_ws/install/setup.bash.",
            ) from exc
        self.action_types = action
        self.message_types = msg
        self.service_types = srv
        self.DiagnosticArray = DiagnosticArray
        self.Image = Image
        self.JointState = JointState
        self.sensor_qos = qos_profile_sensor_data

    @staticmethod
    def _response(response):
        if hasattr(response, "success") and not response.success:
            raise CliError("EXECUTION_FAILED", getattr(response, "message", "ROS 2 request failed"))
        return {slot.lstrip("_"): getattr(response, slot.lstrip("_"), None)
                for slot in getattr(response, "__slots__", ())}

    def _capability(self, module):
        service = self.service_types.GetCapabilities
        response = self.runtime.call(service, f"{module}/get_capabilities", service.Request())
        if not response.success:
            raise CliError("EXECUTION_FAILED", response.message)
        return json.loads(response.json)

    def capabilities(self):
        result = {}
        for module in ("speech", "vision", "display", "motion", "input"):
            if self.runtime.nodes.get(module, True):
                result[module] = self._capability(module)
        return result

    def status(self, module):
        if module == "speech":
            message = self.runtime.one_message(self.message_types.SpeechStatus, "speech/status")
            return {name: getattr(message, name) for name in (
                "lifecycle", "asr_state", "speak_state", "last_audio_age",
                "dropped_blocks", "input_status", "last_error")}
        if module == "display":
            message = self.runtime.one_message(self.message_types.DisplayStatus, "display/status")
            return {name: getattr(message, name) for name in (
                "ready", "expression", "width", "height", "last_error")}
        if module == "input":
            message = self.runtime.one_message(self.message_types.InputStatus, "input/status")
            return {name: getattr(message, name) for name in (
                "lifecycle", "state", "backend", "device_path", "device_name",
                "event_count", "ignored_event_count", "last_error")}
        if module == "motion":
            return self.joint_status()
        if module == "vision":
            message = self.runtime.one_message(self.DiagnosticArray, "vision/status")
            if not message.status:
                return {}
            item = message.status[0]
            return {"level": item.level, "state": item.message, "hardware_id": item.hardware_id,
                    **{value.key: value.value for value in item.values}}
        raise CliError("INVALID_ARGUMENT", f"Unknown capability: {module}")

    def say(self, text, voice="", speed=1, timeout=120):
        action = self.action_types.Speak
        goal = action.Goal(text=text, voice=voice, speed=float(speed))
        response = self.runtime.action(action, "speech/speak", goal, timeout)
        if not response.success:
            raise CliError("EXECUTION_FAILED", response.message)
        return Result(Code.OK, response.message)

    def listen(self, once=False, timeout=None, callback=print):
        def deliver(message):
            callback(message.text)
        self.runtime.messages(self.message_types.AsrResult, "speech/asr", deliver, once, timeout)

    @staticmethod
    def _frame(message, sequence=0):
        channels = 1 if message.encoding in {"mono8", "8UC1"} else 3
        row = np.frombuffer(message.data, dtype=np.uint8).reshape(message.height, message.step)
        image = row[:, :message.width * channels].reshape(
            (message.height, message.width) if channels == 1 else
            (message.height, message.width, channels)
        ).copy()
        encoding = message.encoding
        if encoding == "rgb8":
            image = image[:, :, ::-1]
            encoding = "bgr8"
        elif encoding not in {"bgr8", "mono8", "8UC1"}:
            raise CliError("UNSUPPORTED", f"Unsupported ROS image encoding: {message.encoding}")
        return VisionFrame(sequence, _seconds(message.header.stamp), time.monotonic(), image, encoding)

    def vision_frame(self, timeout=5):
        service = self.service_types.Capture
        response = self.runtime.call(service, "vision/capture", service.Request(), timeout)
        if not response.success:
            raise CliError("EXECUTION_FAILED", response.message)
        return self._frame(response.image)

    def vision_frames(self, timeout=5):
        queue = []
        import threading
        ready = threading.Event()
        self.runtime.wait_for_publisher("vision/image_raw", min(timeout, self.runtime.connect_timeout))

        def receive(message):
            queue[:] = [message]
            ready.set()

        subscription = self.runtime.node.create_subscription(
            self.Image, self.runtime.name("vision/image_raw"), receive, self.sensor_qos
        )
        sequence = 0
        try:
            while True:
                if not ready.wait(timeout):
                    raise CliError("TIMEOUT", "No ROS 2 vision frame received")
                ready.clear()
                message = queue[-1]
                sequence += 1
                yield self._frame(message, sequence)
        finally:
            self.runtime.node.destroy_subscription(subscription)

    def set_expression(self, expression):
        service = self.service_types.SetExpression
        response = self.runtime.call(service, "display/set_expression",
                                     service.Request(expression=expression))
        return self._response(response)

    def set_text(self, region, text, alignment="center"):
        service = self.service_types.SetText
        response = self.runtime.call(service, "display/set_text", service.Request(
            region=region, text=text, duration=0.0, alignment=alignment
        ))
        return self._response(response)

    def clear_text(self, region="all"):
        service = self.service_types.ClearText
        response = self.runtime.call(service, "display/clear_text",
                                     service.Request(region=region))
        return self._response(response)

    def intelligence(self, operation, behavior="", options=None):
        if not self.runtime.nodes.get("intelligence", True):
            raise CliError("UNSUPPORTED", "ROS 2 intelligence 节点已在配置中关闭")
        if operation == "list":
            return self._capability("intelligence")
        if operation in ("status", "config"):
            service = self.service_types.GetBehaviorStatus
            response = self.runtime.call(service, f"intelligence/get_{operation}",
                                         service.Request(behavior=behavior))
            self._response(response)
            return json.loads(response.json)
        service = self.service_types.ControlBehavior
        response = self.runtime.call(service, "intelligence/control",
                                     service.Request(behavior=behavior, command=operation,
                                                     config_json=json.dumps(options or {}, allow_nan=False,
                                                                            ensure_ascii=False)),
                                     timeout=self.command_timeout)
        self._response(response)
        return {"behavior": behavior, "state": response.state, "message": response.message}

    def gesture(self, name, angle=None, bypass_cooldown=False):
        action = self.action_types.Gesture
        response = self.runtime.action(action, "motion/gesture", action.Goal(
            name=name, angle_deg=0.0 if angle is None else float(angle)
        ))
        if not response.success:
            raise CliError("EXECUTION_FAILED", response.message)
        return Result(Code.OK, response.message)

    def _move(self, names, positions_deg, speeds_deg_s):
        action = self.action_types.MoveJoints
        goal = action.Goal(
            names=list(names),
            positions=[math.radians(value) for value in positions_deg],
            velocities=[math.radians(value) for value in speeds_deg_s],
            timeout=float(self.command_timeout),
        )
        response = self.runtime.action(action, "motion/move_joints", goal,
                                       self.command_timeout + 1)
        if not response.success:
            raise CliError("EXECUTION_FAILED", response.message)
        return Result(Code.OK, response.message)

    def move_joint(self, name, position_deg, speed_deg_s):
        return self._move([name], [position_deg], [speed_deg_s])

    def move_relative(self, name, delta_deg, speed_deg_s):
        statuses = self.joint_status()
        status = next((item for item in statuses if item.name == name), None)
        if status is None or not status.position_valid:
            raise CliError("NOT_READY", f"No fresh feedback: {name}")
        target = math.degrees(status.position) + float(delta_deg)
        return self.move_joint(name, target, speed_deg_s), target

    def joint_status(self):
        message = self.runtime.one_message(self.JointState, "motion/joint_states")
        stamp = _seconds(message.header.stamp)
        return [JointStatus(name, position, math.nan, "READY",
                            math.isfinite(position), stamp)
                for name, position in zip(message.name, message.position)]

    def input_events(self, key=None, once=False, timeout=None, callback=print):
        def deliver(message):
            if key and message.input_id != key and message.key_code != key:
                return False
            callback(InputEvent(
                source=message.source,
                input_id=message.input_id,
                key_code=message.key_code,
                event_type=message.event_type,
                timestamp=_seconds(message.stamp),
                monotonic_time=time.monotonic(),
                duration_ms=message.duration_ms,
            ))
            return True
        self.runtime.messages(self.message_types.InputEvent, "input/events", deliver,
                              once, timeout)

    def cancel_active_actions(self):
        return self.runtime.cancel_active_actions()

    def close(self):
        self.runtime.close()
