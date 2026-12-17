import time
import unittest
from dataclasses import replace
from importlib.util import find_spec
from unittest.mock import Mock, call, patch

from tools.windows_hardware_test.config import Joint
from tools.windows_hardware_test.servo_backend import ServoTester


class _Serial:
    is_open = True

    def close(self):
        self.is_open = False


class _Manager:
    def __init__(self, angles):
        self.servos = {}
        self.angles = iter(angles)
        self.origin_calls = []
        self.move_calls = []
        self.query_calls = 0

    def ping(self, servo_id):
        self.servos[servo_id] = object()
        return True

    def query_servo_angle(self, servo_id, fresh=False):
        self.query_calls += 1
        return next(self.angles)

    def set_origin_point(self, servo_id):
        self.origin_calls.append(servo_id)

    def set_servo_angle(self, servo_id, angle, velocity):
        self.move_calls.append((servo_id, angle, velocity))
        return True


class WindowsServoToolTests(unittest.TestCase):
    def setUp(self):
        self.joint = Joint("head_yaw", "头部左右", 102, 1, -50, 50, "release")

    def test_set_origin_reads_before_and_verifies_after(self):
        backend = ServoTester()
        backend.serial = _Serial()
        backend.manager = _Manager([12.3, 0.2])
        result = backend.set_origin(self.joint)
        self.assertEqual(backend.manager.origin_calls, [102])
        self.assertEqual(result["before_deg"], 12.3)
        self.assertEqual(result["after_deg"], 0.2)
        self.assertTrue(result["zero_verified"])

    def test_set_origin_does_not_write_when_preflight_has_no_angle(self):
        backend = ServoTester()
        backend.serial = _Serial()
        backend.manager = _Manager([None])
        with self.assertRaisesRegex(RuntimeError, "预检失败"):
            backend.set_origin(self.joint)
        self.assertEqual(backend.manager.origin_calls, [])

    def test_motion_uses_cached_position_without_querying_servo(self):
        backend = ServoTester()
        backend.serial = _Serial()
        backend.manager = _Manager([])
        backend._positions[self.joint.name] = 10.0
        current, target = backend.move_relative(self.joint, 5.0, 30.0)
        self.assertEqual((current, target), (10.0, 15.0))
        self.assertEqual(backend.manager.query_calls, 0)
        self.assertEqual(backend.manager.move_calls, [(102, 15.0, 30.0)])

    def motion_backend(self, angles, start=0.0):
        backend = ServoTester()
        backend.serial = _Serial()
        backend.manager = _Manager(angles)
        backend._positions[self.joint.name] = start
        return backend

    def test_home_is_absolute_and_does_not_write_origin(self):
        backend = self.motion_backend([], start=10.0)
        with patch("tools.windows_hardware_test.servo_backend.time.sleep"):
            backend.move_to(self.joint, 0, 30)
        self.assertEqual(backend.manager.move_calls, [(102, 0, 30)])
        self.assertEqual(backend.manager.query_calls, 0)
        self.assertEqual(backend.manager.origin_calls, [])
        self.assertEqual(backend.move_relative(self.joint, 5, 30), (0, 5))

    def test_one_click_moves_forward_then_back_and_respects_direction(self):
        backend = self.motion_backend([], start=0)
        with patch("tools.windows_hardware_test.servo_backend.time.sleep") as sleep:
            backend.test_directions(replace(self.joint, direction=-1), 40)
        self.assertEqual(backend.manager.move_calls, [(102, 0, 40), (102, -15, 40), (102, 0, 40)])
        self.assertEqual(backend.manager.query_calls, 0)
        self.assertIn(call(1.0), sleep.call_args_list)
        self.assertEqual(backend.manager.origin_calls, [])

    def test_one_click_homes_first_after_manual_step(self):
        backend = self.motion_backend([], start=10)
        with patch("tools.windows_hardware_test.servo_backend.time.sleep"):
            backend.test_directions(self.joint, 30)
        self.assertEqual([m[1] for m in backend.manager.move_calls], [0, 15, 0])

    def test_limits_checked_before_any_motion(self):
        backend = self.motion_backend([], start=10)
        with self.assertRaises(ValueError):
            backend.test_directions(replace(self.joint, max_deg=12), 30)
        self.assertEqual(backend.manager.move_calls, [])

    def test_one_click_does_not_read_or_verify_feedback(self):
        backend = self.motion_backend([], start=0)
        with patch("tools.windows_hardware_test.servo_backend.time.sleep"):
            backend.test_directions(self.joint, 30)
        self.assertEqual(backend.manager.query_calls, 0)
        self.assertEqual([m[1] for m in backend.manager.move_calls], [0, 15, 0])


@unittest.skipUnless(find_spec("PySide6"), "Windows GUI dependencies unavailable")
class ServoWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication(["servo-test", "-platform", "offscreen"])

    def setUp(self):
        from tools.windows_servo_tool import ui
        ports = [{"device": "COM1", "description": "Mock", "vid": None}]
        with patch.object(ui, "serial_ports", return_value=ports):
            self.window = ui.ServoToolWindow()
        self.addCleanup(self.window.close)
        self.window.audit = Mock()
        self.backend = self.window.backend = Mock(spec=ServoTester)
        self.backend.ping.return_value = True
        self.backend.move_relative.return_value = (0.0, 3.0)
        self.joints = self.window.config.joints

    def click_and_wait(self, button):
        self.assertTrue(button.isEnabled())
        button.click()
        self.assertFalse(self.window.connect_button.isEnabled())
        deadline = time.monotonic() + 3
        while self.window.jobs and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.005)
        self.assertFalse(self.window.jobs)
        self.assertFalse(self.window.busy)

    def test_all_checks_precede_homing_and_buttons_act_on_one_joint(self):
        self.click_and_wait(self.window.connect_button)
        calls = [call[0] for call in self.backend.method_calls]
        self.assertEqual(calls, ["close", "connect"] + ["ping", "read_logical_angle"] * 4
                         + ["move_to"] * 4)
        self.assertEqual([call.args for call in self.backend.move_to.call_args_list],
                         [(joint, 0, 30) for joint in self.joints])
        self.assertEqual([label.text() for label in self.window.rows.values()], ["在线"] * 4)
        self.assertEqual(self.window.grid.itemAtPosition(0, 2).widget().text(), "<b>状态</b>")
        joint = self.joints[-1]
        buttons = self.window.motion_buttons[joint.name]
        self.assertEqual([b.text() for b in buttons], ["−", "+", "一键测试", "回到零位"])
        self.window.angle.setValue(3)
        self.window.velocity.setValue(20)
        self.click_and_wait(buttons[1])
        self.backend.move_relative.assert_called_once_with(joint, 3, 20)
        self.click_and_wait(buttons[2])
        self.backend.test_directions.assert_called_once_with(joint, 20)
        self.click_and_wait(buttons[3])
        self.backend.move_to.assert_called_with(joint, 0, 20)
        self.backend.set_origin.assert_not_called()

    def test_offline_or_unreadable_joint_skips_all_auto_motion(self):
        self.backend.ping.side_effect = [True, False, True, True]
        self.backend.read_logical_angle.side_effect = [0, RuntimeError("无反馈"), 0]
        self.click_and_wait(self.window.connect_button)
        self.backend.move_to.assert_not_called()
        self.assertEqual([label.text() for label in self.window.rows.values()],
                         ["在线", "离线", "离线", "在线"])
        self.assertFalse(self.window.motion_buttons[self.joints[1].name][0].isEnabled())

    def test_home_failure_stops_automatic_motion(self):
        self.backend.move_to.side_effect = [0, RuntimeError("发送失败")]
        self.click_and_wait(self.window.connect_button)
        self.assertEqual(self.backend.move_to.call_count, 2)
        self.assertEqual(self.window.rows[self.joints[1].name].text(), "回零失败")
        self.assertNotIn("全部舵机已回到零位", self.window.log.toPlainText())

    def test_reconnect_clears_calibration_confirmation_and_checks_again(self):
        from PySide6.QtWidgets import QMessageBox
        self.click_and_wait(self.window.connect_button)
        self.window.tabs.setCurrentIndex(1)
        self.backend.read_logical_angle.return_value = 0
        with patch.object(QMessageBox, "warning", return_value=QMessageBox.Yes):
            self.click_and_wait(self.window.release_all_button)
        self.assertEqual(self.backend.release.call_count, 4)
        self.window.safety_check.setChecked(True)
        self.assertTrue(self.window.set_zero_button.isEnabled())
        self.assertFalse(self.window.motion_buttons[self.joints[0].name][2].isEnabled())
        self.backend.ping.return_value = False
        self.click_and_wait(self.window.connect_button)
        self.assertFalse(self.window.set_zero_button.isEnabled())
        self.assertFalse(self.window.online)
        self.assertEqual(self.backend.move_to.call_count, 4)
        self.backend.set_origin.assert_not_called()


if __name__ == "__main__":
    unittest.main()

