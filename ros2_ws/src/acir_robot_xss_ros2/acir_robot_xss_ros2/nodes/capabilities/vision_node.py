from diagnostic_msgs.msg import DiagnosticArray, DiagnosticStatus, KeyValue
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data, QoSProfile, DurabilityPolicy
from sensor_msgs.msg import CameraInfo, Image

from acir_robot_xss.capabilities import Vision
from acir_robot_xss_interfaces.msg import FaceObservation
from acir_robot_xss_interfaces.srv import Capture, GetCapabilities

from ...adapters import vision_frame_to_ros_image
from ...common import json_text, run_node
from ..intelligence.face_perception_node import FacePerceptionEndpoint


class VisionNode(Node):
    def __init__(self, config):
        super().__init__("vision_node", namespace=config.namespace)
        self._frame_id = f"{config.robot_id}_camera_optical_frame"
        self._vision = Vision(); self._vision.start(); self._sequence = -1
        self._image_pub = self.create_publisher(Image, "vision/image_raw", qos_profile_sensor_data)
        info_qos = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self._info_pub = self.create_publisher(CameraInfo, "vision/camera_info", info_qos)
        self._status_pub = self.create_publisher(DiagnosticArray, "vision/status", 10)
        self._face_perception = None
        self.create_service(Capture, "vision/capture", self._capture)
        self.create_service(GetCapabilities, "vision/get_capabilities", self._capabilities)
        self.create_timer(1.0 / config.vision_hz, self._publish_frame)
        self.create_timer(1.0 / config.status_hz, self._publish_status)
        endpoint = None
        try:
            endpoint = FacePerceptionEndpoint(
                self,
                self._vision,
                FaceObservation,
                qos_profile_sensor_data,
            )
            endpoint.start()
            self._face_perception = endpoint
            self.get_logger().info(
                "In-process face perception publishes perception/face_target"
            )
        except Exception as exc:
            if endpoint is not None:
                try:
                    endpoint.close()
                except Exception:
                    pass
            self.get_logger().error(
                f"Face perception unavailable; raw vision remains active: {exc}"
            )

    def _image(self, frame):
        return vision_frame_to_ros_image(
            frame, Image, self.get_clock().now().to_msg(), self._frame_id
        )

    def _publish_frame(self):
        try:
            frame = self._vision.get_latest_frame()
            if frame.sequence == self._sequence:
                return
            self._sequence = frame.sequence
            # Native in-process perception consumes VisionFrame directly. Avoid
            # a full image tobytes() copy while no external ROS image consumer
            # exists; publication resumes automatically after discovery.
            if self._image_pub.get_subscription_count() == 0:
                return
            image = self._image(frame); self._image_pub.publish(image)
            info = self._vision.get_calibration()
            message = CameraInfo(); message.header = image.header; message.width = image.width; message.height = image.height
            if info.get("calibrated"):
                data = info["calibration"]
                message.k = data["camera_matrix"]["data"]
                message.d = data["distortion_coefficients"]["data"]
                message.distortion_model = data.get("distortion_model", "plumb_bob")
            self._info_pub.publish(message)
        except Exception as exc:
            self.get_logger().warning(
                f"Vision frame unavailable: {exc}", throttle_duration_sec=5.0
            )

    def _capture(self, _, response):
        try:
            response.image = self._image(self._vision.get_latest_frame())
            response.success = True
        except Exception as exc:
            response.message = str(exc)
        return response

    def _capabilities(self, _, response):
        response.success = True; response.json = json_text(self._vision.get_capabilities())
        return response

    def _publish_status(self):
        status = self._vision.get_status()
        level = DiagnosticStatus.OK if status["state"] == "STREAMING" else DiagnosticStatus.ERROR
        item = DiagnosticStatus(level=level, name="vision", message=status["state"],
            hardware_id=str(self._vision.config.device), values=[KeyValue(key=k, value=str(v)) for k, v in status.items()])
        message = DiagnosticArray(); message.header.stamp = self.get_clock().now().to_msg(); message.status = [item]
        self._status_pub.publish(message)

    def destroy_node(self):
        if self._face_perception is not None:
            self._face_perception.close()
            self._face_perception = None
        self._vision.close()
        return super().destroy_node()


def main(args=None):
    run_node(VisionNode, args)
