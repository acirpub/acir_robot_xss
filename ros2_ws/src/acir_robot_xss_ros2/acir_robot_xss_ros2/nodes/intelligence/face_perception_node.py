"""In-process face perception endpoint hosted by the ROS vision node.

This is intentionally not a second camera-owning executable. VisionNode passes
its native Vision instance here so detection receives VisionFrame objects without
serialising full images through ROS 2. Only the selected face target is published.
"""

from acir_robot_xss.intelligence.perception.vision import (
    FacePerception,
    FacePerceptionConfig,
)

from ...adapters.face import face_observation_to_ros


class FacePerceptionEndpoint:
    def __init__(self, node, vision, message_type, qos, *, config=None):
        self._node = node
        self._message_type = message_type
        self._publisher = node.create_publisher(
            message_type, "perception/face_target", qos
        )
        self._perception = FacePerception(
            vision,
            config or FacePerceptionConfig.from_yaml(),
        )
        self._subscription = None

    def _publish(self, observation):
        try:
            message = face_observation_to_ros(
                observation,
                self._message_type,
                self._node.get_name(),
            )
            self._publisher.publish(message)
        except Exception as exc:
            self._node.get_logger().error(
                f"Face observation publish failed: {exc}",
                throttle_duration_sec=5.0,
            )

    def start(self):
        self._subscription = self._perception.subscribe(self._publish, capacity=1)
        try:
            self._perception.start()
        except Exception:
            self._subscription.close()
            self._subscription = None
            raise

    def close(self):
        if self._subscription is not None:
            self._subscription.close()
            self._subscription = None
        self._perception.close()
        if self._publisher is not None:
            self._node.destroy_publisher(self._publisher)
            self._publisher = None
