"""Exercise the CLI, behavior registry and face stream without hardware."""
import json
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.cli.dispatcher import dispatch
from src.cli.parser import build_parser
from src.cli.ros2_client import Ros2Client
from src.intelligence import AutoGreet, AutoGreetConfig, FaceFollowConfig, SoundTurnConfig
from src.intelligence.config import decode_options, overlay
from src.intelligence.manager import BehaviorManager
from src.intelligence.perception.vision import FaceDetection, FaceObservation


class AutoGreetTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.
        self.seq = 0
        self.source, self.output = Mock(), Mock()
        self.output.block_reason.return_value = ""
        self.output.greet.return_value = ""
        self.defaults = AutoGreetConfig.from_yaml(ROOT / "configs/intelligence/behavior/auto_greet.yaml")
        self.manager = BehaviorManager(
            {"auto_greet": {}},
            {"auto_greet": lambda c: AutoGreet(self.source, self.output, c, clock=lambda: self.now)},
            loaders={"auto_greet": lambda _: self.defaults})
        self.addCleanup(self.manager.close)

    def control(self, cmd, options=None):
        return self.manager.control("auto_greet", cmd, options)

    def frame(self, identity=1, *, width=100, x=270, age=0., gap=.25):
        self.seq += 1
        self.now += gap
        stamp = time.time() - age
        face = FaceDetection(identity, (x, 100, width, 120), .9, stamp, self.seq, 640, 480)
        faces = (face,) if identity else ()
        observation = FaceObservation(faces, face if identity else None, stamp, self.now, self.seq)
        self.source.subscribe.call_args.args[0](observation)

    def frames(self, count, *args, **kwargs):
        for _ in range(count):
            self.frame(*args, **kwargs)

    def test_once_per_visit_even_after_track_change_and_camera_loss(self):
        self.control("enable")
        self.assertEqual(self.defaults.presence.appear_seconds, .7)
        self.frames(3)
        self.frame(gap=.19)  # 690 ms from entry
        self.output.greet.assert_not_called()
        self.frame(gap=.02)  # 710 ms
        self.output.greet.assert_called_once()
        self.frames(6, None)
        self.frame(2, gap=60)
        self.frames(20, 3)
        self.output.greet.assert_called_once()
        self.frames(21, None)
        self.frames(6, 4)
        self.assertEqual(self.output.greet.call_count, 2)
        self.assertNotEqual(*[call.args[1] for call in self.output.greet.call_args_list])

    def test_short_stale_small_and_off_center(self):
        self.control("enable")
        self.frames(7, age=10.)
        self.frames(7, width=30)
        self.frames(7, x=10)
        self.frames(3)
        self.frame(gap=5.)
        self.frames(2)
        self.output.greet.assert_not_called()

    def test_busy_never_queues_late_welcome(self):
        self.control("enable")
        self.output.block_reason.return_value = "speech_busy"
        self.frames(20)
        self.output.block_reason.return_value = ""
        self.frames(12)
        self.output.greet.assert_not_called()

    def test_user_already_speaking(self):
        self.control("enable")
        self.output.block_reason.return_value = "user_speaking"
        self.frame()
        self.output.block_reason.return_value = ""
        self.frames(12)
        self.output.greet.assert_not_called()

    def test_in_flight_snapshot_pause_reset_and_cooldown(self):
        self.control("enable", {"speech": {"greetings": ["第一条"]}})
        def modify(config, text, cancel):
            self.control("configure", {"speech": {"greetings": ["第二条"]}})
            self.assertEqual(config.speech.greetings, ("第一条",))
            self.assertEqual(text, "第一条")
        self.output.greet.side_effect = modify
        self.frames(6)
        self.assertEqual(self.manager.status("auto_greet")["last_greeting"], "第一条")
        self.output.greet.side_effect = None
        self.control("pause")
        self.frames(10)
        self.control("resume")
        self.frames(26, None)
        self.frames(10)
        self.output.greet.assert_called_once()
        self.frames(6, gap=.25)
        self.frame(gap=31.)
        self.frames(6)
        self.output.greet.assert_called_once()  # no belated greeting after the wait expired
        self.frames(21, None)
        self.frames(6)
        self.assertEqual(self.output.greet.call_args.args[1], "第二条")
        self.control("reset")
        self.frames(10)
        self.assertEqual(self.output.greet.call_count, 2)
        self.assertEqual(self.manager.configuration("auto_greet")["speech"]["greetings"],
                         self.defaults.speech.greetings)
        self.control("disable")
        self.source.subscribe.return_value.close.assert_called_once()

    def test_reject_invalid_patch_atomically(self):
        self.control("enable", {"motion": {"enabled": False}})
        before = self.manager.configuration("auto_greet")
        for options in ({"speech": {"enabled": "false"}}, {"motion": {"gesture": "reset"}},
                        {"detection": {"center_x_min": .95}}, {"detection": []},
                        {"policy": {"unknown": 2}}, {"speech": {"greetings": []}},
                        {"policy": {"cooldown_seconds": float("nan")}}):
            with self.assertRaises(ValueError):
                self.control("configure", options)
            self.assertEqual(before, self.manager.configuration("auto_greet"))
        self.control("disable")
        self.assertTrue(self.manager.configuration("auto_greet")["motion"]["enabled"])

    def test_cli_file_precedence_and_transport(self):
        client = object.__new__(Ros2Client)
        client.runtime = Mock(nodes={})
        service = SimpleNamespace(Request=SimpleNamespace)
        client.service_types = SimpleNamespace(ControlBehavior=service, GetBehaviorStatus=service)
        client.command_timeout = 2
        def call(_, path, request, **kwargs):
            if path == "intelligence/get_config":
                return SimpleNamespace(success=True, json=json.dumps(
                    self.manager.configuration(request.behavior)))
            self.assertEqual(path, "intelligence/control")
            status = self.manager.control(request.behavior, request.command,
                                          decode_options(request.config_json))
            return SimpleNamespace(success=True, state=status["state"], message="OK")
        client.runtime.call.side_effect = call

        def cli(verb, *args):
            parsed = build_parser().parse_args(["intelligence", verb, "auto_greet", *args])
            return dispatch(SimpleNamespace(args=parsed, client=client)).data
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "visit.yaml"
            path.write_text("policy:\n  cooldown_seconds: 120\nspeech:\n  random: false\n",
                            encoding="utf-8")
            cli("enable", "--config", str(path), "--set", "policy.cooldown_seconds=60",
                "--set", "motion.enabled=false", "--greeting", "欢迎光临！")
        current = cli("config")
        self.assertEqual(current["speech"], dict(
            random=False, greetings=["欢迎光临！"], enabled=True,
            known_greetings=list(self.defaults.speech.known_greetings)))
        self.assertFalse(current["motion"]["enabled"])
        self.assertEqual(current["policy"]["cooldown_seconds"], 60)
        cli("configure", "--gesture", "wave_left_hand", "--expression", "neutral")
        self.assertEqual(cli("config")["motion"]["gesture"], "wave_left_hand")
        with self.assertRaises(ValueError):
            cli("configure", "--reset", "--greeting", "hi")
        cli("configure", "--reset")
        self.assertEqual(cli("config")["motion"]["gesture"], "greet")

    def test_head_configs(self):
        for schema, filename, field, value in (
            (SoundTurnConfig, "sound_turn", "speed_deg_s", 50),
            (FaceFollowConfig, "face_follow", "dead_zone_x", .05),
        ):
            base = schema.from_yaml(ROOT / f"configs/intelligence/behavior/{filename}.yaml")
            self.assertEqual(getattr(overlay(base, {field: value}), field), value)
            for invalid in (True, "bad", -1):
                with self.assertRaises(ValueError):
                    overlay(base, {field: invalid})
