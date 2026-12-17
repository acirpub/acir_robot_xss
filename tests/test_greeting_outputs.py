"""Exercise the ROS greeting adapter with deterministic action and service responses."""
from concurrent.futures import Future
from pathlib import Path
import runpy
import sys
import threading
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.intelligence import AutoGreetConfig
from src.intelligence.config import overlay


def resolved(value):
    future = Future()
    future.set_result(value)
    return future


class GreetingOutputTests(unittest.TestCase):
    def setUp(self):
        self.speech, self.arm, self.screen, self.gate = Mock(), Mock(), Mock(), Mock()
        self.gate.greeting_block.return_value = ""
        self.calls = []
        self.cancel = threading.Event()
        self.config = AutoGreetConfig()
        mocks = {
            "rclpy.action": NS(ActionClient=Mock(side_effect=[self.speech, self.arm])),
            "acir_robot_xss_interfaces.action": NS(Gesture=NS(Goal=NS), Speak=NS(Goal=NS)),
            "acir_robot_xss_interfaces.srv": NS(SetExpression=NS(Request=NS)),
        }
        path = ROOT / "ros2_ws/src/acir_robot_xss_ros2/acir_robot_xss_ros2/nodes/intelligence"
        with patch.dict(sys.modules, mocks):
            adapter = runpy.run_path(str(path / "greeting_adapters.py"))["GreetingOutputs"]
        node = Mock()
        node.create_client.return_value = self.screen
        self.output = adapter(node, self.gate)
        self.speech.send_goal_async.side_effect = self.action
        self.arm.send_goal_async.side_effect = self.action
        self.screen.call_async.side_effect = self.display

    def action(self, goal, feedback_callback):
        self.calls.append(getattr(goal, "name", "speak"))
        result = NS(result=NS(success=True))
        return resolved(NS(accepted=True, get_result_async=lambda: resolved(result)))

    def display(self, request):
        self.calls.append(getattr(request, "expression", "restore"))
        return resolved(NS(success=True))

    def test_speak_wave_restore_with_same_token(self):
        warning = self.output.greet(self.config, "hello", self.cancel)
        self.assertEqual(warning, "")
        self.assertEqual(self.calls, ["speak", "happy", "greet", "restore"])
        begin, end = [call.args[0] for call in self.screen.call_async.call_args_list]
        self.assertTrue(begin.temporary_id)
        self.assertEqual(begin.temporary_id, end.temporary_id)
        self.assertTrue(end.restore)
        goal = self.speech.send_goal_async.call_args.args[0]
        self.assertTrue(goal.require_quiet)
        self.assertEqual(goal.quiet_seconds, 1.)

    def test_no_wave_if_speech_loses_quiet_window(self):
        self.speech.send_goal_async.side_effect = None
        failed = NS(result=NS(success=False, message="busy"))
        self.speech.send_goal_async.return_value = resolved(
            NS(accepted=True, get_result_async=lambda: resolved(failed)))
        with self.assertRaisesRegex(RuntimeError, "busy"):
            self.output.greet(self.config, "hello", self.cancel)
        self.screen.call_async.assert_not_called()
        self.arm.send_goal_async.assert_not_called()

    def test_silent_gesture_and_optional_outputs(self):
        silent = overlay(self.config, {"speech": {"enabled": False},
                                       "motion": {"gesture": "wave_left_hand"}})
        self.screen.service_is_ready.return_value = False
        warning = self.output.greet(silent, "", self.cancel)
        self.assertIn("display unavailable", warning)
        self.assertEqual(self.calls, ["wave_left_hand"])
        self.speech.send_goal_async.assert_not_called()

    def test_busy_or_cancelled_never_sends(self):
        self.gate.greeting_block.return_value = "user_speaking"
        with self.assertRaisesRegex(RuntimeError, "user_speaking"):
            self.output.greet(self.config, "hello", self.cancel)
        self.gate.greeting_block.return_value = ""
        self.cancel.set()
        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            self.output.greet(self.config, "hello", self.cancel)
        self.assertEqual(self.calls, [])
