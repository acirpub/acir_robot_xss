"""Behavior lifecycle, priority and data loss without ROS or physical actuators."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "ros2_ws/src/acir_robot_xss_ros2"))

from acir_robot_xss_ros2.nodes.capabilities.head_stream_gate import HeadStreamGate
from src.cli.client import RobotClient
from src.cli.dispatcher import dispatch
from src.cli.errors import CliError
from src.cli.parser import build_parser
from src.intelligence.manager import BehaviorManager
from src.intelligence.behavior import FaceFollow, FaceFollowConfig, FaceFollowStatus
from src.intelligence.behavior.face_follow.ros2_adapters import stream_health


class IntelligenceTests(unittest.TestCase):
    def test_commands(self):
        for command in ("list", "status", "status face_follow", "enable face_follow",
                        "disable face_follow", "pause face_follow", "resume face_follow"):
            args = build_parser().parse_args(["intelligence", *command.split()])
            client = Mock()
            dispatch(SimpleNamespace(args=args, client=client))
            client.intelligence.assert_called_once_with(*command.partition(" ")[::2])
        with self.assertRaises(CliError):
            RobotClient.intelligence(None, "enable", "face_follow")

    def test_manager(self):
        follow = Mock()
        follow.get_status.return_value = FaceFollowStatus("SEARCHING", True, False, None, None, None)
        factory = Mock(return_value=follow)
        manager = BehaviorManager({"face_follow": {"resources": ["head_yaw"]},
                                   "other": {"resources": ["head_yaw"]}},
                                  {"face_follow": factory, "other": factory})
        control = lambda cmd: manager.control("face_follow", cmd)
        self.assertEqual(manager.status()["face_follow"]["state"], "DISABLED")
        with self.assertRaises(ValueError):
            control("resume")
        with self.assertRaises(ValueError):
            manager.control("unknown", "enable")
        control("enable")
        control("enable")
        follow.start.assert_called_once()
        with self.assertRaises(RuntimeError):
            manager.control("other", "enable")
        control("pause")
        follow.pause.assert_called_once()
        follow.get_status.return_value = FaceFollowStatus("PAUSED", True, True, None, None, None)
        control("resume")
        follow.resume.assert_called_once()
        control("disable")
        control("disable")
        follow.close.assert_called_once()
        follow.start.side_effect = RuntimeError("no feedback")
        with self.assertRaises(RuntimeError):
            control("enable")
        self.assertEqual(follow.close.call_count, 2)
        self.assertEqual(manager.status("face_follow")["state"], "ERROR")
        follow.start.side_effect = None
        control("enable")
        manager.close()
        self.assertFalse(manager.status("face_follow")["enabled"])

    def test_manual_priority(self):
        now = 0.
        gate = HeadStreamGate(clock=lambda: now)
        send = Mock()
        with gate.manual(False):
            gate.stream(send, [])
        with gate.manual(True):
            now = 10.
            gate.stream(send, [])
        now = 12.9
        gate.stream(send, [])
        send.assert_called_once()
        now = 13.
        gate.stream(send, [])
        self.assertEqual(send.call_count, 2)

    def test_outage_does_not_trigger_home(self):
        faces = Mock()
        motion = Mock(manual_override=False, sound_until=0.)
        motion.feedback_fresh.return_value = True
        empty = SimpleNamespace(target=None, monotonic_time=1.)
        faces.get_latest.return_value = empty
        follow = FaceFollow(faces, motion, FaceFollowConfig(),
                            stream_health=lambda now: stream_health(faces, motion, now))
        follow._return_home = Mock()
        follow.state = "READY"
        follow._started_at = 0.
        follow._on_observation(empty)
        follow._step(7.)
        self.assertEqual(follow.get_status().state, "WAITING_DATA")
        motion.manual_override = True
        follow._step(8.)
        self.assertEqual(follow.get_status().state, "MANUAL_OVERRIDE")
        motion.manual_override = False
        empty.monotonic_time = 9.
        follow._on_observation(empty)
        follow._step(9.)
        follow._return_home.assert_not_called()
        empty.monotonic_time = 15.
        follow._on_observation(empty)
        follow._step(15.)
        follow._return_home.assert_called_once()
