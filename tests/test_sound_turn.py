"""Deterministic sound-localization tests without microphones, ROS or serial I/O."""
import math
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.capabilities.motion import JointCapability, JointStatus
from src.intelligence.behavior import SoundTurn, SoundTurnConfig
from src.intelligence.behavior.sound_turn.direction import absolute_yaw
from src.intelligence.speech import AsrResult
from src.intelligence.speech.vad.segmenter import voiced_intervals


class Motion:
    manual_override = False

    def __init__(self):
        self.commands = []
        self.angle = 0.
        self.age = 0.

    def get_capabilities(self):
        return [JointCapability("head_yaw", -.6, .6, .5)]

    def get_status(self):
        return [JointStatus("head_yaw", math.radians(self.angle), 0., "IDLE",
                            True, time.time() - self.age)]

    def turn_to_sound(self, command, until):
        self.commands.append((command, until))


class SoundTests(unittest.TestCase):
    def setUp(self):
        self.reader = Mock()
        self.reader.read.return_value = (112., True)
        self.speech = Mock()
        self.speech.get_status.return_value = dict(speak_state="IDLE")
        self.motion = Motion()
        self.turn = SoundTurn(self.speech, self.motion, SoundTurnConfig.from_yaml(),
                              reader_factory=lambda: self.reader, clock=lambda: 100.)
        self.addCleanup(self.turn.close)
        with patch("threading.Thread.start"):
            self.turn.start()

    def emit(self, phrase="你好，小算算！", uid="1", spans=((98., 99.),)):
        self.turn._on_asr(AsrResult(uid, phrase, time.time(), spans))
        return self.turn.get_status().last_decision

    def samples(self, *angles):
        self.turn._samples.extend((98. + i * .1, x) for i, x in enumerate(angles))

    def test_calibration(self):
        config = self.turn.config
        self.assertEqual(absolute_yaw(config, 112, 10), -20)
        self.assertEqual(absolute_yaw(config, 42, 10), 50)
        self.assertEqual(absolute_yaw(SoundTurnConfig(mount="body"), 42, 10), 40)
        self.assertEqual(absolute_yaw(SoundTurnConfig(front_deg=350, sign=-1), 10, 0), 20)
        self.assertRaises(ValueError, SoundTurnConfig, sign=0)
        self.assertRaises(ValueError, SoundTurnConfig, speed_deg_s=math.nan)

    def test_only_matching_segment_with_dominant_voice(self):
        self.samples(-30, -29, -31, 80)
        self.turn._samples.extend([(97., 65), (99.5, 65)])
        self.assertEqual(self.emit("你好吗"), "")
        self.assertEqual(self.emit(), "command_sent")
        cmd, until = self.motion.commands[0]
        self.assertAlmostEqual(math.degrees(cmd.position), -30.)
        self.assertAlmostEqual(cmd.velocity, .5)
        self.assertAlmostEqual(until, 101. + math.radians(30) / .5)
        self.assertEqual(self.turn.get_status().valid_samples, 4)
        self.emit()
        self.assertEqual(self.emit(uid="2"), "cooldown")
        self.assertEqual(len(self.motion.commands), 1)

    def test_manual_override_and_limit(self):
        self.samples(90, 90, 90, 90)
        self.motion.manual_override = True
        self.assertEqual(self.emit(), "manual_override")
        self.motion.manual_override = False
        self.motion.age = 3.
        self.assertEqual(self.emit(uid="2"), "stale_yaw")
        self.motion.age = 0.
        self.assertEqual(self.emit(uid="3"), "command_sent")
        self.assertEqual(self.motion.commands[0][0].position, .6)

    def test_unreliable_or_unrelated_never_moves(self):
        self.assertEqual(self.emit(spans=()), "invalid_timing")
        self.assertEqual(self.emit(uid="2", spans=((70., 75.),)), "expired")
        self.assertEqual(self.emit(uid="3"), "insufficient_samples")
        self.samples(35, -35, 35, -35)
        self.assertEqual(self.emit(uid="4"), "unstable_direction")
        self.turn._samples.clear()
        self.samples(179, -179, 179)
        self.assertEqual(self.emit(uid="5"), "outside_sector")
        self.turn._samples.clear()
        self.samples(2, 1, 3)
        self.assertEqual(self.emit(uid="6"), "dead_zone")
        self.assertFalse(self.motion.commands)

    def test_pause_drops_direction_history(self):
        self.samples(30, 30, 30)
        self.turn.pause()
        self.emit()
        self.turn.resume()
        self.assertEqual(self.emit(uid="2"), "insufficient_samples")
        self.turn.disable()
        self.samples(30, 30, 30)
        self.emit(uid="3")
        self.assertFalse(self.motion.commands)

    def test_missing_usb_does_not_leak(self):
        self.turn.close()
        self.reader.read.side_effect = PermissionError("USB denied")
        with self.assertRaises(PermissionError):
            self.turn.start()
        self.assertFalse(self.turn.get_status().enabled)
        self.assertEqual(self.reader.close.call_count, 2)

    def test_tts_and_invalid_pose_do_not_contribute(self):
        self.speech.get_status.return_value = {"speak_state": "PLAYING"}
        self.turn._sample()
        self.speech.get_status.return_value = {"speak_state": "IDLE"}
        self.motion.age = 2.
        self.turn._sample()
        self.assertFalse(self.turn._samples)
        self.motion.age = 0.
        self.motion.angle = 10.
        self.turn._sample()
        self.assertEqual(list(self.turn._samples), [(100., -20.)])

    def test_disconnect_stops_sampling_and_releases_once(self):
        self.reader.read.side_effect = OSError("USB disconnected")
        with patch.object(self.turn._stop, "wait", return_value=False), self.assertLogs(level="ERROR"):
            self.turn._poll()
        self.assertEqual(self.turn.get_status().state, "ERROR")
        self.assertEqual(self.reader.read.call_count, 4)  # startup probe and three failures
        self.turn.close()
        self.reader.close.assert_called_once()

    def test_speech_trigger(self):
        self.turn.config = SoundTurnConfig(trigger="speech")
        self.samples(30, 30, 30)
        self.assertEqual(self.emit("请介绍一下实验室"), "command_sent")

    def test_vad_overlap_and_gap(self):
        spans = [(1., 2.5), (2.1, 2.9), (3.2, 4.2)]
        self.assertEqual(voiced_intervals(spans, 4., range(20), 10, 0.), ((2., 2.9), (3.2, 4.)))
        self.assertEqual(voiced_intervals(spans, 4., range(20), 10, 2.1), ())
