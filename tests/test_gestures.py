import math
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from capabilities import GestureConfig, Gestures  # noqa: E402
from capabilities.motion.gestures.policy import GesturePolicy  # noqa: E402
from capabilities.types import CapabilityError, Code, Result  # noqa: E402


class Clock:
    def __init__(self): self.value = 100.
    def __call__(self): return self.value
    def sleep(self, seconds): self.value += seconds


class FakeMotion:
    def __init__(self, names):
        self.config = SimpleNamespace(joints=tuple(
            SimpleNamespace(name=name, min_position=-1., max_position=1.,
                            max_velocity=2., tolerance=.01)
            for name in names
        ))
        self.positions = {name: 0. for name in names}
        self.commands = []
        self.stops = []

    def get_status(self):
        return tuple(SimpleNamespace(name=name, position=value, position_valid=True, state="IDLE")
                     for name, value in self.positions.items())

    def set_positions(self, targets):
        targets = tuple(targets)
        self.commands.append(targets)
        for target in targets:
            self.positions[target.name] = target.position
        return Result()

    def stop(self, names):
        self.stops.append(tuple(names))
        return Result()


class GestureTests(unittest.TestCase):
    def build(self, names, **overrides):
        clock = Clock()
        config = GestureConfig(**overrides)
        motion = FakeMotion(names)
        gestures = Gestures(motion, config, policy=GesturePolicy(clock),
                            clock=clock, sleep=clock.sleep)
        return gestures, motion, clock

    def test_available_is_derived_from_installed_joints(self):
        gestures, _, _ = self.build(("head_pitch", "right_arm_swing"))
        self.assertEqual(gestures.available,
                         {"none", "nod", "head_up", "head_down", "wave_right_hand",
                          "greet", "move_right_arm", "reset"})

    def test_directional_head_turns_are_relative_and_do_not_return(self):
        gestures, motion, _ = self.build(("head_yaw",))
        gestures.run("turn_head_right")
        self.assertAlmostEqual(motion.positions["head_yaw"], math.radians(15))
        gestures.run("turn_head_left")
        self.assertAlmostEqual(motion.positions["head_yaw"], 0)

    def test_nod_respects_margin_returns_to_baseline_and_cools_down(self):
        gestures, motion, _ = self.build(("head_pitch",), nod_angle_deg=50,
                                         nod_safety_margin_deg=10,
                                         nod_cooldown_seconds=30)
        motion.positions["head_pitch"] = math.radians(40)
        gestures.run("nod")
        positions = [batch[0].position for batch in motion.commands]
        self.assertAlmostEqual(positions[0], math.radians(47.2957795), places=6)
        # Configured fake joint max is 1 rad; keep a ten-degree margin.
        self.assertAlmostEqual(positions[0], 1 - math.radians(10), places=6)
        self.assertAlmostEqual(positions[-1], math.radians(40), places=6)
        with self.assertRaises(CapabilityError) as caught:
            gestures.run("nod")
        self.assertEqual(caught.exception.code, Code.BUSY)
        gestures.run("nod", bypass_cooldown=True)
        self.assertEqual(len(motion.commands), 4)

    def test_head_up_and_down_match_old_relative_fifteen_degree_moves(self):
        gestures, motion, clock = self.build(("head_pitch",), head_pitch_angle_deg=15,
                                              pause_seconds=.2)
        gestures.run("head_up")
        self.assertAlmostEqual(motion.positions["head_pitch"], math.radians(-15))
        gestures.run("head_down")
        self.assertAlmostEqual(motion.positions["head_pitch"], 0)
        self.assertAlmostEqual(clock.value, 100.4)

    def test_nod_streams_return_command_without_waiting_for_arrival(self):
        class RecoveringMotion(FakeMotion):
            def __init__(self):
                super().__init__(("head_pitch",))
                self.stuck = False
                self.first_command = True
            def get_status(self):
                return (SimpleNamespace(
                    name="head_pitch", position=self.positions["head_pitch"],
                    position_valid=True, state="MOVING" if self.stuck else "IDLE",
                ),)
            def set_positions(self, targets):
                targets = tuple(targets)
                self.commands.append(targets)
                self.positions["head_pitch"] = targets[0].position
                if self.first_command:
                    self.first_command = False
                    self.stuck = True
                return Result()
            def stop(self, names):
                self.stops.append(tuple(names))
                self.stuck = False
                return Result()
        clock = Clock()
        motion = RecoveringMotion()
        gestures = Gestures(motion, GestureConfig(), policy=GesturePolicy(clock),
                            clock=clock, sleep=clock.sleep)
        gestures.run("nod")
        self.assertEqual(len(motion.commands), 2)
        self.assertFalse(motion.stops)
        self.assertAlmostEqual(motion.commands[-1][0].position, 0)
        self.assertAlmostEqual(motion.positions["head_pitch"], 0)

    def test_nod_does_not_depend_on_arrival_policy_or_stop_each_step(self):
        class StuckMotion(FakeMotion):
            def __init__(self):
                super().__init__(("head_pitch",))
                self.config.arrival_policy = "warn"
                self.moving = False
            def get_status(self):
                return (SimpleNamespace(
                    name="head_pitch", position=self.positions["head_pitch"],
                    position_valid=True, state="MOVING" if self.moving else "IDLE",
                ),)
            def set_positions(self, targets):
                targets = tuple(targets); self.commands.append(targets)
                self.positions["head_pitch"] = targets[0].position; self.moving = True
                return Result()
            def stop(self, names):
                self.stops.append(tuple(names)); self.moving = False
                return Result()
        clock = Clock(); motion = StuckMotion()
        gestures = Gestures(motion, GestureConfig(), policy=GesturePolicy(clock),
                            clock=clock, sleep=clock.sleep)
        gestures.run("nod")
        self.assertEqual(len(motion.commands), 2)
        self.assertFalse(motion.stops)
        self.assertAlmostEqual(motion.positions["head_pitch"], 0)

    def test_greet_matches_old_absolute_wave_and_returns_home(self):
        gestures, motion, _ = self.build(("right_arm_swing",), wave_center_deg=30,
                                         wave_amplitude_deg=10, wave_cycles=2)
        motion.config.joints[0].home_position = 0
        motion.positions["right_arm_swing"] = math.radians(-5)
        gestures.run("greet")
        positions = [batch[0].position for batch in motion.commands]
        self.assertEqual(len(positions), 6)
        self.assertAlmostEqual(positions[0], math.radians(30))
        self.assertEqual(
            [round(math.degrees(value)) for value in positions],
            [30, 20, 40, 20, 40, 0],
        )

    def test_shake_is_absolute_about_zero_and_returns_home(self):
        gestures, motion, _ = self.build(("head_yaw",), shake_angle_deg=30,
                                         shake_cycles=2)
        motion.config.joints[0].home_position = 0
        motion.positions["head_yaw"] = math.radians(10)
        gestures.run("shake_head")
        positions = [round(math.degrees(batch[0].position)) for batch in motion.commands]
        self.assertEqual(positions, [30, -30, 30, -30, 0])

    def test_arm_and_point_pose_hold_five_seconds_then_reset_side(self):
        gestures, motion, clock = self.build(
            ("left_arm_swing", "left_arm_point"),
            arm_motion_angle_deg=45, point_angle_deg=30,
            arm_idle_return_seconds=5, pause_seconds=.2,
        )
        gestures.run("move_left_arm")
        self.assertAlmostEqual(motion.commands[0][0].position, math.radians(45))
        self.assertEqual({target.name for target in motion.commands[1]},
                         {"left_arm_swing", "left_arm_point"})
        self.assertTrue(all(target.position == 0 for target in motion.commands[1]))
        self.assertAlmostEqual(clock.value, 105.)
        gestures.run("point_left")
        self.assertAlmostEqual(motion.commands[2][0].position, math.radians(30))
        self.assertTrue(all(target.position == 0 for target in motion.commands[3]))
        self.assertAlmostEqual(clock.value, 110.)

    def test_explicit_arm_angle_changes_commanded_target(self):
        gestures, motion, _ = self.build(("left_arm_swing",), arm_idle_return_seconds=5)
        motion.config.joints[0].max_position = math.radians(150)
        gestures.run("move_left_arm", 30)
        gestures.run("move_left_arm", 90)
        outward = [motion.commands[0][0].position, motion.commands[2][0].position]
        self.assertEqual([round(math.degrees(value)) for value in outward], [30, 90])

    def test_surprise_moves_both_arms_absolute_then_resets_all_joints(self):
        gestures, motion, _ = self.build(
            ("head_yaw", "head_pitch", "left_arm_swing", "right_arm_swing",
             "left_arm_point", "right_arm_point"),
            surprise_angle_deg=20,
        )
        motion.positions["left_arm_swing"] = math.radians(-10)
        motion.positions["right_arm_swing"] = math.radians(5)
        gestures.run("surprise")
        self.assertEqual(len(motion.commands), 2)
        self.assertEqual({t.name for t in motion.commands[0]},
                         {"left_arm_swing", "right_arm_swing"})
        self.assertTrue(all(round(math.degrees(t.position)) == 20
                            for t in motion.commands[0]))
        self.assertEqual({t.name for t in motion.commands[-1]}, set(motion.positions))
        self.assertTrue(all(t.position == 0 for t in motion.commands[-1]))

    def test_unavailable_gesture_never_writes(self):
        gestures, motion, _ = self.build(("head_yaw",))
        with self.assertRaises(CapabilityError) as caught:
            gestures.run("greet")
        self.assertEqual(caught.exception.code, Code.UNSUPPORTED)
        self.assertFalse(motion.commands)

    def test_reset_uses_configured_logical_home(self):
        gestures, motion, _ = self.build(("head_pitch",))
        motion.config.joints[0].home_position = math.radians(12)
        motion.positions["head_pitch"] = math.radians(-5)
        gestures.run("reset")
        self.assertEqual(len(motion.commands), 1)
        self.assertAlmostEqual(motion.commands[0][0].position, math.radians(12))

    def test_out_of_range_start_logs_error_but_allows_recovery(self):
        gestures, motion, _ = self.build(("head_pitch",))
        motion.positions["head_pitch"] = -1.1
        with self.assertLogs("capabilities.motion.gestures.api", level="ERROR") as captured:
            status = gestures._status("head_pitch")
        self.assertEqual(status.position, -1.1)
        self.assertIn("GESTURE_START_OUT_OF_RANGE", "\n".join(captured.output))

    def test_home_retries_then_accepts_small_configured_residual(self):
        class ResidualMotion(FakeMotion):
            def __init__(self):
                super().__init__(("head_pitch",))
                self.positions["head_pitch"] = math.radians(10)
                self.moving = False
            def get_status(self):
                return (SimpleNamespace(
                    name="head_pitch", position=self.positions["head_pitch"],
                    position_valid=True, state="MOVING" if self.moving else "IDLE",
                ),)
            def set_positions(self, targets):
                targets = tuple(targets)
                self.commands.append(targets)
                self.positions["head_pitch"] = math.radians(2.1)
                self.moving = True
                return Result()
            def stop(self, names):
                self.stops.append(tuple(names)); self.moving = False
                return Result()
        clock = Clock(); motion = ResidualMotion()
        gestures = Gestures(
            motion, GestureConfig(home_acceptance_deg=3, home_retry_count=1),
            policy=GesturePolicy(clock), clock=clock, sleep=clock.sleep,
        )
        gestures.zero_all()
        self.assertEqual(len(motion.commands), 2)
        self.assertAlmostEqual(math.degrees(motion.positions["head_pitch"]), 2.1)

    def test_startup_home_continues_after_one_joint_failure(self):
        class PartiallyOfflineMotion(FakeMotion):
            def get_status(self):
                return tuple(SimpleNamespace(
                    name=name,
                    position=value,
                    position_valid=name != "head_pitch",
                    state="OFFLINE" if name == "head_pitch" else "IDLE",
                ) for name, value in self.positions.items())

        clock = Clock()
        motion = PartiallyOfflineMotion(("head_pitch", "left_arm_swing"))
        motion.positions["left_arm_swing"] = math.radians(20)
        gestures = Gestures(
            motion, GestureConfig(), policy=GesturePolicy(clock),
            clock=clock, sleep=clock.sleep,
        )
        with self.assertLogs("capabilities.motion.gestures.api", level="ERROR"):
            result = gestures.zero_all(continue_on_error=True)
        self.assertEqual(result.code, Code.DEVICE_ERROR)
        self.assertIn("head_pitch", result.data["failed"])
        self.assertIn("left_arm_swing", result.data["succeeded"])
        self.assertAlmostEqual(motion.positions["left_arm_swing"], 0)


if __name__ == "__main__":
    unittest.main()
