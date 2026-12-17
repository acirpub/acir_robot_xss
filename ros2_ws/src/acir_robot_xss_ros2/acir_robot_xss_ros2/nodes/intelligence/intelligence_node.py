"""Resident ROS 2 host for runtime-controlled behaviors."""
import time
from dataclasses import replace

from diagnostic_msgs.msg import DiagnosticArray, DiagnosticStatus, KeyValue
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import JointState
from std_msgs.msg import Bool

from acir_robot_xss.capabilities._support import config_path, config_values
from acir_robot_xss.intelligence.manager import BehaviorManager
from acir_robot_xss.intelligence.config import decode_options, overlay
from acir_robot_xss.intelligence.behavior import AutoGreet, AutoGreetConfig
from acir_robot_xss.intelligence.behavior import FaceFollow, FaceFollowConfig, SoundTurn, SoundTurnConfig
from acir_robot_xss.intelligence.behavior.face_follow.ros2_adapters import (
    RosFacePerceptionSource, RosMotionClient, follow_lock, stream_health,
)
from acir_robot_xss_interfaces.msg import FaceObservation, JointCommand
from acir_robot_xss_interfaces.srv import ControlBehavior, GetBehaviorStatus, GetCapabilities

from ...adapters import ros_to_face_observation
from ...common import json_text, run_node
from .timed_speech import TimedSpeech
from .greeting_adapters import GreetingOutputs


class ManagedHeadBehavior:
    """One host owns the stream lock even while both behaviors are enabled."""
    def start(self):
        self._host._acquire_head(self)
        self._prepare()
        super().start()

    def close(self):
        try:
            super().close()
        finally:
            self._host._release_head(self)


class ManagedFollow(ManagedHeadBehavior, FaceFollow):
    def __init__(self, node, perception, motion, config):
        super().__init__(perception, motion, replace(config, enabled=True),
                         stream_health=lambda now: stream_health(perception, motion, now))
        self._host = node

    def _prepare(self):
        self.perception.wait_for_observation(2.0)
        problem = self._stream_health(time.monotonic())
        if problem and problem not in ("MANUAL_OVERRIDE", "SOUND_TURN"):
            raise RuntimeError(problem)


class ManagedSoundTurn(ManagedHeadBehavior, SoundTurn):
    def __init__(self, node, config):
        self._host = node
        super().__init__(node._timed_speech, node._motion, config)

    def _prepare(self):
        self.speech.require_ready()


class IntelligenceNode(Node):
    def __init__(self, config):
        super().__init__("intelligence_node", namespace=config.namespace)
        self._config = config
        self._root, data = config_values(config_path("intelligence"))
        self._manager = BehaviorManager(
            data["behaviors"],
            {"face_follow": self._follow, "sound_turn": self._sound_turn, "auto_greet": self._greet},
            loaders={
                "face_follow": lambda spec: replace(self._defaults(spec, FaceFollowConfig), enabled=True),
                "sound_turn": lambda spec: self._defaults(spec, SoundTurnConfig),
                "auto_greet": lambda spec: self._defaults(spec, AutoGreetConfig),
            },
            shared_resources={frozenset(("face_follow", "sound_turn")): {"head_yaw"}})
        self._head_lock = follow_lock(self)
        self._head_users = set()
        self._timed_speech = TimedSpeech(self)
        self._greeting = GreetingOutputs(self, self._timed_speech)
        self._faces = RosFacePerceptionSource(
            self, FaceObservation, qos_profile_sensor_data, ros_to_face_observation)
        self._faces.start()
        self._motion = RosMotionClient(self, JointState, JointCommand, GetCapabilities)
        self.create_subscription(Bool, "motion/head/stream_blocked", self._override, 1)
        # Keep client responses and sensor callbacks runnable while enable waits.
        self._control_group = MutuallyExclusiveCallbackGroup()
        for srv, path, handler in (
            (GetCapabilities, "get_capabilities", self._list),
            (GetBehaviorStatus, "get_status", self._status),
            (GetBehaviorStatus, "get_config", self._get_config),
            (ControlBehavior, "control", self._control),
        ):
            self.create_service(srv, "intelligence/" + path, handler,
                                callback_group=self._control_group)
        self._pub = self.create_publisher(DiagnosticArray, "intelligence/status", 10)
        self.create_timer(1.0 / config.status_hz, self._publish, callback_group=self._control_group)
        self._pending = {k for k, s in self._manager.specs.items()
                         if s.get("available", True) and s.get("auto_start", False)}
        if self._pending:
            self._deadline = time.monotonic() + 60
            self._startup = self.create_timer(3.0, self._auto_start, callback_group=self._control_group)
        self.get_logger().info(f"Registered behaviors: {list(self._manager.specs)}, auto_start={sorted(self._pending)}")

    def _override(self, msg):
        self._motion.manual_override = msg.data

    def _acquire_head(self, user):
        if not self._head_users:
            self._head_lock.acquire()
            self._head_users.add(user)
            self._motion.start(timeout=2.0)
        else:
            self._head_users.add(user)

    def _release_head(self, user):
        self._head_users.discard(user)
        if not self._head_users:
            self._head_lock.release()

    def _defaults(self, spec, schema):
        _, values = config_values(self._root / spec["config"])
        return overlay(schema(), values)

    def _sound_turn(self, config):
        return ManagedSoundTurn(self, config)

    def _follow(self, config):
        return ManagedFollow(self, self._faces, self._motion, config)

    def _greet(self, config):
        return AutoGreet(self._faces, self._greeting, config, timing_log=self.get_logger().info)

    def _apply(self, name, command, options=None):
        if command == "enable":
            for dep in self._manager.specs.get(name, {}).get("requires", ()):
                if not self._config.nodes.get(dep, True):
                    raise RuntimeError(f"Required node disabled: {dep}")
        return self._manager.control(name, command, options)

    def _auto_start(self):
        for name in sorted(self._pending):
            try:
                self._apply(name, "enable")
                self._pending.remove(name)
            except Exception as exc:
                self.get_logger().warning(f"Auto-start {name}: {exc}", throttle_duration_sec=10.)
        if not self._pending or time.monotonic() >= self._deadline:
            self._startup.cancel()

    def _list(self, _, response):
        response.json = json_text(self._manager.specs)
        response.success = True
        return response

    def _status(self, request, response):
        try:
            response.json = json_text(self._manager.status(request.behavior))
            response.success = True
        except ValueError as exc:
            response.message = str(exc)
        return response

    def _get_config(self, request, response):
        try:
            response.json = json_text(self._manager.configuration(request.behavior))
            response.success = True
        except Exception as exc:
            response.message = str(exc)
        return response

    def _control(self, request, response):
        name, command = request.behavior, request.command
        try:
            if not name:
                raise ValueError("Behavior name is required")
            status = self._apply(name, command, decode_options(request.config_json))
            if command in ("enable", "disable"):
                self._pending.discard(name)
            response.success = True
            response.state = status["state"]
            response.message = f"{name}: {response.state}"
            self.get_logger().info(f"{command} {response.message}")
        except Exception as exc:
            response.message = str(exc)
            self.get_logger().warning(f"{command} {name}: {exc}")
        return response

    def _publish(self):
        msg = DiagnosticArray()
        msg.header.stamp = self.get_clock().now().to_msg()
        for name, data in self._manager.status().items():
            msg.status.append(DiagnosticStatus(
                name=name, hardware_id=self._config.robot_id,
                level=DiagnosticStatus.WARN if data["last_error"] else DiagnosticStatus.OK,
                message=data["state"],
                values=[KeyValue(key=k, value=str(v)) for k, v in data.items()]))
        self._pub.publish(msg)

    def destroy_node(self):
        self._manager.close()
        self._greeting.close()
        self._timed_speech.close()
        self._motion.close()
        self._faces.close()
        return super().destroy_node()


def main(args=None):
    run_node(IntelligenceNode, args)
