import importlib.util
import json
from pathlib import Path
import ssl
import sys
import threading
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "direct_dialogue_robot",
    ROOT / "examples/dialogue_robot/direct_dialogue_robot.py",
)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


class DialogueDecisionTests(unittest.TestCase):
    def _interruptible_robot(self):
        robot = MODULE.DialogueRobot.__new__(MODULE.DialogueRobot)
        robot.input_bindings = {"enter": "interrupt_and_listen"}
        robot._speech_guard = threading.Lock()
        robot._ui_guard = threading.Lock()
        robot._ui_epoch = 0
        robot._ui_timer = None
        robot.listening_text = "正在聆听"
        robot.speaking_text = "正在说话"

        class Display:
            def __init__(self):
                self.calls = []
            def set_text(self, *args, **kwargs):
                self.calls.append((args, kwargs))
            def set_expression(self, *_args, **_kwargs):
                pass
        robot.display = Display()
        return robot

    def test_enter_pressed_cancels_current_tts_and_shows_listening(self):
        robot = self._interruptible_robot()

        class Task:
            done = False
            cancelled = False
            def cancel(self):
                self.cancelled = True
        task = Task()
        robot._speech_task = task
        event = SimpleNamespace(event_type="pressed", input_id="enter", key_code="KEY_ENTER")
        robot._on_input(event)
        self.assertTrue(task.cancelled)
        self.assertEqual(robot.display.calls[-2][0][:2], ("top", "正在聆听"))
        self.assertEqual(robot.display.calls[-1][0][:2], ("bottom", ""))

    def test_release_or_unbound_key_does_not_cancel_tts(self):
        robot = self._interruptible_robot()

        class Task:
            done = False
            cancelled = False
            def cancel(self):
                self.cancelled = True
        task = Task()
        robot._speech_task = task
        robot._on_input(SimpleNamespace(event_type="released", input_id="enter", key_code="KEY_ENTER"))
        robot._on_input(SimpleNamespace(event_type="pressed", input_id="space", key_code="KEY_SPACE"))
        self.assertFalse(task.cancelled)

    def test_cancelled_tts_is_a_normal_interruption(self):
        robot = self._interruptible_robot()
        robot.spoken_text_duration = 5
        robot.speech_config = SimpleNamespace(max_speak_seconds=30)

        class Task:
            done = True
            def wait(self, _timeout):
                return SimpleNamespace(code=MODULE.Code.CANCELLED, message="Playback cancelled")
        robot.speech = SimpleNamespace(speak=lambda _text: Task())
        robot.actions = SimpleNamespace(run=lambda _action, _angle=None, **_kwargs: None)
        robot._speech_task = None
        result = robot.perform(MODULE.Decision("测试播报", "neutral", "none"))
        self.assertEqual(result.code, MODULE.Code.CANCELLED)
        self.assertEqual(robot.display.calls[-2][0][:2], ("top", "正在聆听"))
        self.assertEqual(robot.display.calls[-1][0][:2], ("bottom", ""))

    def test_valid_decision(self):
        value = MODULE.parse_decision(
            json.dumps({"reply": "您好", "expression": "happy", "action": "nod"}),
            {"neutral", "happy"}, {"none", "nod"}, 20,
        )
        self.assertEqual(value.reply, "您好")
        self.assertEqual(value.action, "nod")

    def test_explicit_head_direction_overrides_wrong_model_action(self):
        decision = MODULE.Decision("转右啦", "neutral", "nod")
        value = MODULE.apply_explicit_action_rules(
            "头往右转", decision, {"none", "nod", "turn_head_right"}
        )
        self.assertEqual(value.action, "turn_head_right")
        self.assertEqual(value.reply, "好的，我试试。")

    def test_explicit_head_up_and_down_are_deterministic(self):
        actions = {"none", "nod", "head_up", "head_down"}
        up = MODULE.apply_explicit_action_rules(
            "请把头抬起来", MODULE.Decision("好的", "neutral", "nod"), actions,
        )
        down = MODULE.apply_explicit_action_rules(
            "请低头", MODULE.Decision("好的", "neutral", "nod"), actions,
        )
        self.assertEqual(up.action, "head_up")
        self.assertEqual(down.action, "head_down")

    def test_explicit_arm_angles_bypass_model_guessing(self):
        actions = {"none", "move_left_arm", "move_right_arm"}
        thirty = MODULE.apply_explicit_action_rules(
            "左手抬到30度", MODULE.Decision("", "neutral", "none"), actions,
        )
        ninety = MODULE.apply_explicit_action_rules(
            "请把左臂抬到九十度", MODULE.Decision("", "neutral", "none"), actions,
        )
        self.assertEqual((thirty.action, thirty.angle_deg), ("move_left_arm", 30.))
        self.assertEqual((ninety.action, ninety.angle_deg), ("move_left_arm", 90.))

    def test_angle_parser_supports_full_width_digits_and_rejects_unsafe_values(self):
        self.assertEqual(MODULE.explicit_angle_degrees("抬到９０°"), 90.)
        self.assertEqual(MODULE.explicit_angle_degrees("抬到一百五十度"), 150.)
        self.assertIsNone(MODULE.explicit_angle_degrees("抬到200度"))

    def test_expression_only_request_suppresses_unrequested_motion(self):
        decision = MODULE.Decision("看我的", "surprise", "nod")
        value = MODULE.apply_explicit_action_rules(
            "做个神奇的表情", decision, {"none", "nod"}
        )
        self.assertEqual(value.expression, "surprise")
        self.assertEqual(value.action, "none")

    def test_negated_head_turn_never_moves(self):
        decision = MODULE.Decision("好的", "neutral", "turn_head_right")
        value = MODULE.apply_explicit_action_rules(
            "不要把头往右转", decision, {"none", "turn_head_right"}
        )
        self.assertEqual(value.action, "none")

    def test_unrelated_model_nod_is_suppressed(self):
        decision = MODULE.Decision("我在等您开口", "happy", "nod")
        value = MODULE.apply_explicit_action_rules(
            "你在干什么呢", decision, {"none", "nod"}
        )
        self.assertEqual(value.action, "none")

    def test_explicit_nod_is_retained(self):
        decision = MODULE.Decision("好的", "neutral", "nod")
        value = MODULE.apply_explicit_action_rules(
            "请点点头", decision, {"none", "nod"}
        )
        self.assertEqual(value.action, "nod")
        self.assertTrue(value.explicit_action)

    def test_explicit_nod_overrides_wrong_or_missing_model_action(self):
        value = MODULE.apply_explicit_action_rules(
            "请点点头", MODULE.Decision("好的", "neutral", "none"), {"none", "nod"},
        )
        self.assertEqual(value.action, "nod")
        self.assertTrue(value.explicit_action)

    def test_markdown_json_is_accepted(self):
        value = MODULE.parse_decision(
            '```json\n{"reply":"你好","expression":"neutral","action":"none"}\n```',
            {"neutral"}, {"none"}, 20,
        )
        self.assertEqual(value.expression, "neutral")

    def test_unknown_expression_and_action_degrade_without_hardware_execution(self):
        value = MODULE.parse_decision(
            json.dumps({"reply": "你好", "expression": "angry", "action": "servo_105_180"}),
            {"neutral"}, {"none"}, 20,
        )
        self.assertEqual(value.expression, "neutral")
        self.assertEqual(value.action, "none")

    def test_extra_hardware_parameters_are_rejected(self):
        payload = {"reply": "你好", "expression": "neutral", "action": "none", "angle": 180}
        with self.assertRaises(ValueError):
            MODULE.parse_decision(json.dumps(payload), {"neutral"}, {"none"}, 20)

    def test_endpoint(self):
        self.assertEqual(MODULE._endpoint("https://example.com/v1"),
                         "https://example.com/v1/chat/completions")
        self.assertEqual(MODULE._endpoint("https://example.com/v1/chat/completions"),
                         "https://example.com/v1/chat/completions")

    def test_tls_context_keeps_certificate_verification_enabled(self):
        context = MODULE.trusted_ssl_context()
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)

    def test_gesture_that_never_reports_arrival_still_streams_timed_return(self):
        class LooseMotion:
            def __init__(self):
                joint = SimpleNamespace(name="head_pitch", min_position=-1., max_position=1., max_velocity=1.)
                self.config = SimpleNamespace(joints=(joint,))
                self.position = 0.
                self.state = "IDLE"
                self.commands = []
                self.stops = 0
            def get_status(self):
                return (SimpleNamespace(name="head_pitch", position=self.position,
                                        position_valid=True, state=self.state),)
            def set_positions(self, targets):
                target = targets[0]
                self.commands.append(target.position)
                # Deliberately finish 2 degrees away: outside the production
                # 1.5-degree tolerance but adequate for an expressive gesture.
                self.position = target.position + math.radians(2)
                self.state = "MOVING"
                return SimpleNamespace(code=MODULE.Code.OK, message="")
            def stop(self, names):
                self.stops += 1
                self.state = "IDLE"
                return SimpleNamespace(code=MODULE.Code.OK, message="")
        import math
        motion = LooseMotion()
        MODULE.SafeActions(motion).run("nod")
        self.assertEqual(len(motion.commands), 2)
        self.assertAlmostEqual(motion.commands[-1], 0)
        self.assertEqual(motion.stops, 0)

    def test_startup_zero_commands_every_nonzero_configured_joint(self):
        class ZeroMotion:
            def __init__(self):
                self.config = SimpleNamespace(joints=(
                    SimpleNamespace(name="head_yaw", min_position=-1., max_position=1.,
                                    max_velocity=1., tolerance=.01),
                    SimpleNamespace(name="left_arm_swing", min_position=-1., max_position=1.,
                                    max_velocity=2., tolerance=.01),
                ))
                self.positions = {"head_yaw": .2, "left_arm_swing": -.3}
                self.commands = []
            def get_status(self):
                return tuple(SimpleNamespace(name=name, position=value, position_valid=True, state="IDLE")
                             for name, value in self.positions.items())
            def set_positions(self, targets):
                target = targets[0]
                self.commands.append(target)
                self.positions[target.name] = target.position
                return SimpleNamespace(code=MODULE.Code.OK, message="")
            def stop(self, names):
                return SimpleNamespace(code=MODULE.Code.OK, message="")
        motion = ZeroMotion()
        MODULE.SafeActions(motion).zero_all()
        self.assertEqual([target.name for target in motion.commands], ["head_yaw", "left_arm_swing"])
        self.assertTrue(all(target.position == 0 for target in motion.commands))


if __name__ == "__main__":
    unittest.main()
