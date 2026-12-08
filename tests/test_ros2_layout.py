from pathlib import Path
import sys
import unittest
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ros2_ws" / "src" / "acir_robot_xss_ros2"))

from acir_robot_xss_ros2.common import load_ros_config

ROOT = Path(__file__).resolve().parents[1]


class Ros2LayoutTests(unittest.TestCase):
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
        self.assertIn("python_executable:", raw)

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
        for name in ("speech", "camera", "screen", "motion", "input", "robot_state"):
            self.assertTrue((module / f"{name}_node.py").is_file())
            self.assertIn(f'"{name}_node = ', setup)
        self.assertFalse((module / "voice_node.py").exists())
        self.assertFalse(
            (ROOT / "ros2_ws" / "src" / "acir_robot_xss_interfaces" /
             "msg" / "VoiceStatus.msg").exists()
        )

    def test_cli_has_configurable_direct_and_ros2_clients(self):
        config = (ROOT / "configs" / "cli" / "config.yaml").read_text(encoding="utf-8")
        self.assertIn("backend:", config)
        self.assertTrue((ROOT / "src" / "cli" / "direct_client.py").is_file())
        self.assertTrue((ROOT / "src" / "cli" / "ros2_client.py").is_file())
        self.assertTrue((ROOT / "src" / "cli" / "client_factory.py").is_file())


if __name__ == "__main__":
    unittest.main()
