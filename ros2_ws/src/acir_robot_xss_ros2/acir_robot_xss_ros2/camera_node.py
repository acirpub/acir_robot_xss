from diagnostic_msgs.msg import DiagnosticArray, DiagnosticStatus, KeyValue
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data, QoSProfile, DurabilityPolicy
from sensor_msgs.msg import CameraInfo, Image

from acir_robot_xss.capabilities import Camera
from acir_robot_xss_interfaces.srv import Capture, GetCapabilities

from .common import json_text, run_node


class CameraNode(Node):
    def __init__(self, config):
        super().__init__("camera_node", namespace=config.namespace)
        self._frame_id = f"{config.robot_id}_camera_optical_frame"
        self._camera = Camera(); self._camera.start(); self._sequence = -1
        self._image_pub = self.create_publisher(Image, "camera/image_raw", qos_profile_sensor_data)
        info_qos = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self._info_pub = self.create_publisher(CameraInfo, "camera/camera_info", info_qos)
        self._status_pub = self.create_publisher(DiagnosticArray, "camera/status", 10)
        self.create_service(Capture, "camera/capture", self._capture)
        self.create_service(GetCapabilities, "camera/get_capabilities", self._capabilities)
        self.create_timer(1.0 / config.camera_hz, self._publish_frame)
        self.create_timer(1.0 / config.status_hz, self._publish_status)

    def _image(self, frame):
        image = Image()
        image.header.stamp = self.get_clock().now().to_msg(); image.header.frame_id = self._frame_id
        image.height, image.width = frame.image.shape[:2]
        image.encoding = frame.encoding; image.is_bigendian = False
        image.step = int(frame.image.strides[0]); image.data = frame.image.tobytes()
        return image

    def _publish_frame(self):
        try:
            frame = self._camera.get_latest_frame()
            if frame.sequence == self._sequence:
                return
            self._sequence = frame.sequence
            image = self._image(frame); self._image_pub.publish(image)
            info = self._camera.get_calibration()
            message = CameraInfo(); message.header = image.header; message.width = image.width; message.height = image.height
            if info.get("calibrated"):
                data = info["calibration"]
                message.k = data["camera_matrix"]["data"]
                message.d = data["distortion_coefficients"]["data"]
                message.distortion_model = data.get("distortion_model", "plumb_bob")
            self._info_pub.publish(message)
        except Exception as exc:
            self.get_logger().warning(f"Camera frame unavailable: {exc}")

    def _capture(self, _, response):
        try:
            response.image = self._image(self._camera.get_latest_frame())
            response.success = True
        except Exception as exc:
            response.message = str(exc)
        return response

    def _capabilities(self, _, response):
        response.success = True; response.json = json_text(self._camera.get_capabilities())
        return response

    def _publish_status(self):
        status = self._camera.get_status()
        level = DiagnosticStatus.OK if status["state"] == "STREAMING" else DiagnosticStatus.ERROR
        item = DiagnosticStatus(level=level, name="camera", message=status["state"],
            hardware_id=str(self._camera.config.device), values=[KeyValue(key=k, value=str(v)) for k, v in status.items()])
        message = DiagnosticArray(); message.header.stamp = self.get_clock().now().to_msg(); message.status = [item]
        self._status_pub.publish(message)

    def destroy_node(self):
        self._camera.close()
        return super().destroy_node()


def main(args=None):
    run_node(CameraNode, args)
