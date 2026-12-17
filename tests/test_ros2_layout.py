from pathlib import Path
import sys
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "ros2_ws" / "src" / "acir_robot_xss_ros2"))

from acir_robot_xss_ros2.common import json_text, load_ros_config
from acir_robot_xss_ros2.adapters import (
    face_observation_to_ros,
    joint_statuses_to_ros_state,
    ros_to_face_observation,
    vision_frame_to_ros_image,
)
from capabilities.motion import JointCapability
from intelligence.perception.vision import FaceDetection, FaceObservation

class Ros2LayoutTests(unittest.TestCase):
    def test_ros_json_preserves_joint_capability_limits(self):
        import json
        value = JointCapability("head_yaw", -1.0, 1.0, 2.0)
        decoded = json.loads(json_text({"joints": [value]}))
        self.assertEqual(decoded["joints"][0]["name"], "head_yaw")
        self.assertEqual(decoded["joints"][0]["max_velocity"], 2.0)

    def test_dialogue_examples_are_outside_automated_tests(self):
        example = ROOT / "examples" / "dialogue_robot"
        self.assertTrue((example / "direct_dialogue_robot.py").is_file())
        self.assertTrue((example / "ros2_dialogue_robot.py").is_file())
        self.assertTrue((example / "run_ros2_dialogue.sh").is_file())
        self.assertTrue((example / "dialogue_robot_config.yaml").is_file())
        self.assertFalse((ROOT / "tests" / "dialogue_robot_test.py").exists())

    def test_ros_configuration_is_stable_and_not_ip_based(self):
        config = load_ros_config(ROOT / "configs" / "ros2" / "config.yaml")
        self.assertTrue(config.namespace.startswith("/xss_"))
        self.assertNotIn("192.168", config.namespace)
        self.assertGreaterEqual(config.domain_id, 0)
        self.assertLessEqual(config.domain_id, 232)
        raw = (ROOT / "configs" / "ros2" / "config.yaml").read_text(encoding="utf-8")
        self.assertNotIn("python_executable:", raw)
        self.assertTrue(config.motion_home_enabled)
        self.assertEqual(config.motion_home_failure_policy, "warn")

    def test_interface_manifest_lists_every_declared_file(self):
        package = ROOT / "ros2_ws" / "src" / "acir_robot_xss_interfaces"
        cmake = (package / "CMakeLists.txt").read_text(encoding="utf-8")
        for folder in ("msg", "srv", "action"):
            for path in (package / folder).glob("*.*"):
                self.assertIn(f'"{folder}/{path.name}"', cmake)

    def test_ros_packages_have_valid_package_xml(self):
        base = ROOT / "ros2_ws" / "src"
        for name in ("acir_robot_xss_interfaces", "acir_robot_xss_ros2"):
            root = ET.parse(base / name / "package.xml").getroot()
            self.assertEqual(root.findtext("name"), name)

    def test_all_node_entry_points_exist(self):
        package = ROOT / "ros2_ws" / "src" / "acir_robot_xss_ros2"
        setup = (package / "setup.py").read_text(encoding="utf-8")
        module = package / "acir_robot_xss_ros2"
        for name in ("speech", "vision", "display", "motion", "input", "robot_state"):
            group = "system" if name == "robot_state" else "capabilities"
            self.assertTrue((module / "nodes" / group / f"{name}_node.py").is_file())
            self.assertIn(f'"{name}_node = ', setup)
            self.assertFalse((module / f"{name}_node.py").exists())
        self.assertTrue((module / "nodes" / "intelligence" / "__init__.py").is_file())
        self.assertTrue((module / "adapters" / "image.py").is_file())
        self.assertTrue((module / "adapters" / "motion.py").is_file())
        self.assertFalse(
            (ROOT / "ros2_ws" / "src" / "acir_robot_xss_interfaces" /
             "msg" / "VoiceStatus.msg").exists()
        )

    def test_ros_adapters_convert_native_contracts_without_hardware(self):
        class Header:
            stamp = None
            frame_id = ""

        class Image:
            def __init__(self):
                self.header = Header(); self.data = b""

        class Frame:
            import numpy as np
            image = np.zeros((2, 3, 3), dtype=np.uint8)
            encoding = "bgr8"

        image = vision_frame_to_ros_image(Frame(), Image, "stamp", "camera")
        self.assertEqual((image.width, image.height, image.step), (3, 2, 9))
        self.assertEqual((image.header.stamp, image.header.frame_id), ("stamp", "camera"))

        class JointState:
            def __init__(self):
                self.header = Header(); self.name = []; self.position = []
                self.velocity = []; self.effort = []

        class Status:
            name = "head_yaw"; position = .2; position_valid = True

        state = joint_statuses_to_ros_state([Status()], JointState, "stamp")
        self.assertEqual(state.name, ["head_yaw"])
        self.assertEqual(state.position, [.2])

    def test_face_adapter_transports_target_without_image(self):
        class Stamp:
            sec = 0
            nanosec = 0

        class Header:
            def __init__(self):
                self.stamp = Stamp()
                self.frame_id = ""

        class Message:
            def __init__(self):
                self.header = Header()
                self.frame_sequence = 0
                self.detected = False
                self.track_id = -1
                self.bbox_x = self.bbox_y = 0.0
                self.bbox_width = self.bbox_height = 0.0
                self.center_x = self.center_y = 0.0
                self.confidence = 0.0
                self.image_width = self.image_height = 0

        target = FaceDetection(
            4, (64.0, 48.0, 128.0, 96.0), .9, 12.25, 8, 640, 480,
            person_id="tian", landmarks=((10., 20.),) * 5,
        )
        native = FaceObservation((target,), target, 12.25, 3.0, 8)
        message = face_observation_to_ros(native, Message, "camera")
        restored = ros_to_face_observation(message, monotonic_time=4.0)
        self.assertTrue(message.detected)
        self.assertAlmostEqual(message.center_x, .2)
        self.assertAlmostEqual(message.center_y, .2)
        self.assertEqual(restored.target.track_id, 4)
        self.assertEqual(restored.target.person_id, "tian")
        self.assertFalse(restored.target.identity_pending)
        self.assertFalse(hasattr(message, "landmarks"))
        self.assertEqual(restored.target.bbox, target.bbox)
        self.assertEqual(restored.monotonic_time, 4.0)

    def test_cli_has_configurable_direct_and_ros2_clients(self):
        config = (ROOT / "configs" / "cli" / "config.yaml").read_text(encoding="utf-8")
        self.assertIn("backend:", config)
        self.assertTrue((ROOT / "src" / "cli" / "direct_client.py").is_file())
        self.assertTrue((ROOT / "src" / "cli" / "ros2_client.py").is_file())
        self.assertTrue((ROOT / "src" / "cli" / "client_factory.py").is_file())

    def test_ros2_start_script_does_not_start_face_follow_behavior(self):
        script = (ROOT / "tools" / "ros2" / "start_ros2.sh").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("face_follow", script)
        self.assertNotIn("face_detection", script)


if __name__ == "__main__":
    unittest.main()
