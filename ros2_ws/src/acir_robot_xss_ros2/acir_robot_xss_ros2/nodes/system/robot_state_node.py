from importlib.metadata import PackageNotFoundError, version
import time

from diagnostic_msgs.msg import DiagnosticArray, DiagnosticStatus, KeyValue
from rclpy.node import Node
from sensor_msgs.msg import JointState

from acir_robot_xss.capabilities._support import config_path, config_values
from acir_robot_xss_interfaces.msg import InputStatus, DisplayStatus, SpeechStatus
from acir_robot_xss_interfaces.srv import GetRobotInfo

from ...common import run_node


class RobotStateNode(Node):
    def __init__(self, config):
        super().__init__("robot_state_node", namespace=config.namespace)
        self._config = config; self._seen = {}
        self._status_pub = self.create_publisher(DiagnosticArray, "robot/status", 10)
        self.create_subscription(SpeechStatus, "speech/status", lambda m: self._record("speech", m), 10)
        self.create_subscription(DisplayStatus, "display/status", lambda m: self._record("display", m), 10)
        self.create_subscription(InputStatus, "input/status", lambda m: self._record("input", m), 10)
        self.create_subscription(DiagnosticArray, "vision/status", lambda m: self._record("vision", m), 10)
        self.create_subscription(DiagnosticArray, "intelligence/status", lambda m: self._record("intelligence", m), 10)
        self.create_subscription(JointState, "motion/joint_states", lambda m: self._record("motion", m), 10)
        self.create_service(GetRobotInfo, "robot/get_info", self._info)
        self.create_timer(1.0 / config.status_hz, self._publish)

    def _record(self, name, message):
        self._seen[name] = (time.monotonic(), message)

    def _info(self, _, response):
        response.robot_id = self._config.robot_id; response.ros_namespace = self._config.namespace
        try:
            _, robot = config_values(config_path("ros2").parent.parent / "robot.yaml")
            response.profile = str(robot.get("profile", ""))
        except Exception:
            response.profile = ""
        try: response.sdk_version = version("acir-robot-xss-capabilities")
        except PackageNotFoundError: response.sdk_version = "source"
        response.capabilities = [name for name, enabled in self._config.nodes.items()
                                 if enabled and name != "robot_state"]
        return response

    def _publish(self):
        now = time.monotonic(); statuses = []
        for name, enabled in self._config.nodes.items():
            if not enabled or name == "robot_state": continue
            age = now - self._seen[name][0] if name in self._seen else float("inf")
            level = DiagnosticStatus.OK if age < 3 else DiagnosticStatus.WARN
            statuses.append(DiagnosticStatus(level=level, name=name,
                message="ONLINE" if level == DiagnosticStatus.OK else "NO RECENT STATUS",
                hardware_id=self._config.robot_id, values=[KeyValue(key="age", value=str(age))]))
        message = DiagnosticArray(); message.header.stamp = self.get_clock().now().to_msg(); message.status = statuses
        self._status_pub.publish(message)


def main(args=None):
    run_node(RobotStateNode, args)
