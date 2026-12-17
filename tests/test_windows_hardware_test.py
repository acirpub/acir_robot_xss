import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from tools.windows_hardware_test.config import available_profiles, load_config
from tools.windows_hardware_test.report import ITEMS, save_report


class WindowsHardwareTestConfigTests(unittest.TestCase):
    def test_profiles_load_with_four_safe_test_joints(self):
        self.assertEqual(available_profiles(), ["M2601", "N2601"])
        for profile in available_profiles():
            config = load_config(profile)
            self.assertEqual(len(config.joints), 4)
            self.assertEqual({joint.servo_id for joint in config.joints}, {101, 102, 103, 104})
            self.assertLessEqual(config.test_angle_deg, 5)
            self.assertTrue(all(joint.min_deg < joint.max_deg for joint in config.joints))

    def test_report_outputs_json_and_html(self):
        results = {name: {"result": "通过", "notes": "人工确认"} for name in ITEMS}
        with tempfile.TemporaryDirectory() as directory:
            with patch("tools.windows_hardware_test.report.output_dir", return_value=Path(directory)):
                json_path, html_path = save_report("M2601", "测试员", results)
            self.assertTrue(json_path.is_file())
            self.assertTrue(html_path.is_file())
            self.assertIn("测试员", json_path.read_text(encoding="utf-8"))
            self.assertIn("小算算机器人硬件检测报告", html_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

