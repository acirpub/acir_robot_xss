"""ROS 2 client adapters used by the face-follow example.

These adapters deliberately expose only the small native interfaces consumed by
FacePerception and FaceFollow. Hardware ownership remains in vision_node and
motion_node.
"""

import json
import math
import threading
import time

import numpy as np

try:
    from ....capabilities._support import DeviceLock, Events
    from ....capabilities.motion import JointCapability, JointStatus
    from ....capabilities.types import CapabilityError, Code, Result
    from ....capabilities.vision import VisionFrame
except ImportError:
    from capabilities._support import DeviceLock, Events
    from capabilities.motion import JointCapability, JointStatus
    from capabilities.types import CapabilityError, Code, Result
    from capabilities.vision import VisionFrame


def follow_lock(node):
    return DeviceLock(f"face_follow:{node.get_namespace()}")


def stream_health(perception, motion, now, max_age=1.0):
    if motion.manual_override:
        return "MANUAL_OVERRIDE"
    if now < getattr(motion, "sound_until", 0.):
        return "SOUND_TURN"
    if not motion.feedback_fresh(now, max_age):
        return "No fresh head feedback on motion/joint_states"
    try:
        if now - perception.get_latest().monotonic_time <= max_age:
            return ""
    except CapabilityError:
        pass
    return "No fresh observations on perception/face_target"


def _stamp_seconds(stamp):
    return float(stamp.sec) + float(stamp.nanosec) / 1_000_000_000.0


class RosVisionSource:
    """Vision-like source backed only by the ROS image topic."""

    def __init__(self, node, image_type, qos, topic="vision/image_raw"):
        self.state = "STOPPED"
        self.last_error = ""
        self._node = node
        self._events = Events()
        self._sequence = 0
        self._frame_ready = threading.Event()
        self._subscription = node.create_subscription(
            image_type, topic, self._receive, qos
        )

    @staticmethod
    def _image(message):
        channels = 1 if message.encoding in {"mono8", "8UC1"} else 3
        row = np.frombuffer(message.data, dtype=np.uint8).reshape(
            message.height, message.step
        )
        image = row[:, :message.width * channels].reshape(
            (message.height, message.width)
            if channels == 1
            else (message.height, message.width, channels)
        ).copy()
        if message.encoding == "rgb8":
            image = image[:, :, ::-1].copy()
        elif message.encoding in {"mono8", "8UC1"}:
            image = np.repeat(image[:, :, None], 3, axis=2)
        elif message.encoding != "bgr8":
            raise CapabilityError(
                Code.UNSUPPORTED,
                f"Unsupported ROS image encoding: {message.encoding}",
            )
        return image

    def _receive(self, message):
        if self.state != "READY":
            return
        try:
            image = self._image(message)
            self._sequence += 1
            frame = VisionFrame(
                self._sequence,
                _stamp_seconds(message.header.stamp),
                time.monotonic(),
                image,
                "bgr8",
            )
            self._events.publish(frame)
            self._frame_ready.set()
            self.last_error = ""
        except Exception as exc:
            self.last_error = str(exc)
            self._node.get_logger().error(f"ROS image rejected: {exc}")

    def start(self):
        self.state = "READY"

    def wait_for_frame(self, timeout):
        if not self._frame_ready.wait(timeout):
            raise CapabilityError(
                Code.TIMEOUT, "No frame received from ROS topic vision/image_raw"
            )

    def subscribe_frames(self, callback, capacity=1):
        if self.state != "READY":
            raise CapabilityError(Code.NOT_READY, "ROS vision source is not ready")
        return self._events.subscribe(callback, capacity)

    def close(self):
        self.state = "STOPPED"
        self._events.close()
        if self._subscription is not None:
            self._node.destroy_subscription(self._subscription)
            self._subscription = None

    stop = close


class RosFacePerceptionSource:
    """FacePerception-like source backed by a lightweight ROS target topic."""

    def __init__(self, node, observation_type, qos, converter,
                 topic="perception/face_target"):
        self.state = "STOPPED"
        self.last_error = ""
        self._node = node
        self._events = Events()
        self._observation_ready = threading.Event()
        self._converter = converter
        self._latest = None
        self._subscription = node.create_subscription(
            observation_type, topic, self._receive, qos
        )

    def _receive(self, message):
        if self.state != "READY":
            return
        try:
            observation = self._converter(message)
            self._latest = observation
            self._events.publish(observation)
            self._observation_ready.set()
            self.last_error = ""
        except Exception as exc:
            self.last_error = str(exc)
            self._node.get_logger().error(f"ROS face observation rejected: {exc}")

    def start(self):
        self.state = "READY"

    def wait_for_observation(self, timeout):
        if not self._observation_ready.wait(timeout):
            raise CapabilityError(
                Code.TIMEOUT,
                "No observation received from ROS topic perception/face_target",
            )

    def get_latest(self):
        if self.state != "READY":
            raise CapabilityError(Code.NOT_READY, "ROS face perception is not ready")
        if self._latest is None:
            raise CapabilityError(Code.NOT_READY, "No face observation yet")
        return self._latest

    def get_status(self):
        target = self._latest.target if self._latest is not None else None
        return {
            "state": self.state,
            "frame_sequence": (
                self._latest.frame_sequence if self._latest is not None else 0
            ),
            "target_id": target.track_id if target is not None else None,
            "last_error": self.last_error,
        }

    def subscribe(self, callback, capacity=1):
        if self.state != "READY":
            raise CapabilityError(Code.NOT_READY, "ROS face perception is not ready")
        return self._events.subscribe(callback, capacity)

    def close(self):
        self.state = "STOPPED"
        self._events.close()
        if self._subscription is not None:
            self._node.destroy_subscription(self._subscription)
            self._subscription = None

    stop = close


class RosMotionClient:
    """Motion-like client backed by ROS feedback, capability and command APIs."""

    def __init__(self, node, joint_state_type, joint_command_type,
                 capabilities_service_type):
        self.state = "STOPPED"
        self.last_error = ""
        self._node = node
        self._joint_command_type = joint_command_type
        self._capabilities_service_type = capabilities_service_type
        self._guard = threading.RLock()
        self._feedback_ready = threading.Event()
        self._feedback_at = None
        self._manual_override = False
        self.sound_until = 0.
        self._statuses = ()
        self._capabilities = ()
        self._head_publisher = node.create_publisher(
            joint_command_type, "motion/head/cmd_stream", 10
        )
        self._joint_subscription = node.create_subscription(
            joint_state_type, "motion/joint_states", self._receive_joints, 10
        )
        self._capabilities_client = node.create_client(
            capabilities_service_type, "motion/get_capabilities"
        )

    def _receive_joints(self, message):
        stamp = _stamp_seconds(message.header.stamp)
        statuses = tuple(
            JointStatus(name, position, math.nan, "READY", math.isfinite(position), stamp)
            for name, position in zip(message.name, message.position)
        )
        with self._guard:
            self._statuses = statuses
            self._feedback_at = time.monotonic()
        if statuses:
            self._feedback_ready.set()

    def feedback_fresh(self, now, max_age):
        with self._guard:
            valid = {item.name for item in self._statuses if item.position_valid}
            return (self._feedback_at is not None and now - self._feedback_at <= max_age
                    and bool(self._capabilities)
                    and all(item.name in valid for item in self._capabilities))

    @staticmethod
    def _wait_future(future, timeout):
        done = threading.Event()
        future.add_done_callback(lambda _: done.set())
        if not done.wait(timeout):
            raise CapabilityError(Code.TIMEOUT, "ROS service response timed out")
        exception = future.exception()
        if exception is not None:
            raise CapabilityError(Code.DEVICE_ERROR, str(exception))
        return future.result()

    def start(self, timeout=5.0):
        if not self._capabilities_client.wait_for_service(timeout_sec=timeout):
            raise CapabilityError(
                Code.NOT_READY, "ROS service motion/get_capabilities is unavailable"
            )
        future = self._capabilities_client.call_async(
            self._capabilities_service_type.Request()
        )
        response = self._wait_future(future, timeout)
        if not response.success:
            raise CapabilityError(Code.DEVICE_ERROR, response.message)
        raw = json.loads(response.json)
        joints = raw.get("joints", raw) if isinstance(raw, dict) else raw
        if isinstance(joints, dict):
            joints = [
                {"name": name, **metadata}
                for name, metadata in joints.items()
                if isinstance(metadata, dict)
            ]
        if joints and isinstance(joints[0], str):
            raise CapabilityError(
                Code.NOT_READY,
                "motion/get_capabilities returned names without limits; "
                "rebuild and restart the updated ROS 2 motion node",
            )
        capabilities = tuple(JointCapability(
            item["name"],
            float(item["min_position"]),
            float(item["max_position"]),
            float(item["max_velocity"]),
        ) for item in joints if item["name"].startswith("head_"))
        if not capabilities:
            raise CapabilityError(Code.UNSUPPORTED, "ROS motion node has no head joints")
        self._capabilities = capabilities
        self.state = "READY"
        if not self._feedback_ready.wait(timeout):
            self.state = "STOPPED"
            raise CapabilityError(
                Code.TIMEOUT, "No feedback received from ROS topic motion/joint_states"
            )

    def get_capabilities(self):
        if self.state != "READY":
            raise CapabilityError(Code.NOT_READY, "ROS motion client is not ready")
        return self._capabilities

    def get_status(self):
        if self.state != "READY":
            raise CapabilityError(Code.NOT_READY, "ROS motion client is not ready")
        with self._guard:
            return self._statuses

    @property
    def manual_override(self):
        return self._manual_override

    @manual_override.setter
    def manual_override(self, value):
        with self._guard:
            self._manual_override = value
            if value:
                self.sound_until = 0.

    def turn_to_sound(self, command, until):
        with self._guard:
            if self.manual_override or time.monotonic() < self.sound_until:
                raise CapabilityError(Code.BUSY, "Head is occupied")
            self._publish([command])
            self.sound_until = until

    def set_positions(self, targets):
        # Recheck under the same lock as sound publication: a face callback
        # may have passed stream_health just before a greeting arrived.
        with self._guard:
            if self.manual_override or time.monotonic() < self.sound_until:
                raise CapabilityError(Code.BUSY, "Head is occupied")
            return self._publish(targets)

    def _publish(self, targets):
        if self.state != "READY":
            raise CapabilityError(Code.NOT_READY, "ROS motion client is not ready")
        targets = tuple(targets)
        if not targets or any(not item.name.startswith("head_") for item in targets):
            raise CapabilityError(Code.INVALID_ARGUMENT, "Only head targets are accepted")
        message = self._joint_command_type()
        message.names = [item.name for item in targets]
        message.positions = [float(item.position) for item in targets]
        message.velocities = [float(item.velocity) for item in targets]
        self._head_publisher.publish(message)
        return Result(Code.OK, "Head target published through ROS 2")

    def close(self):
        self.state = "STOPPED"
        if self._joint_subscription is not None:
            self._node.destroy_subscription(self._joint_subscription)
            self._joint_subscription = None
        if self._head_publisher is not None:
            self._node.destroy_publisher(self._head_publisher)
            self._head_publisher = None
        if self._capabilities_client is not None:
            self._node.destroy_client(self._capabilities_client)
            self._capabilities_client = None

    stop = close
