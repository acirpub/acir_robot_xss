"""Exercise the identity path without an enrolled person, ROS, GPU or camera."""
from dataclasses import replace
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from src.cli.commands import person
from src.cli.dispatcher import dispatch
from src.cli.parser import build_parser
from src.intelligence.behavior.auto_greet.behavior import AutoGreet
from src.intelligence.behavior.auto_greet.config import AutoGreetConfig
from src.intelligence.config import overlay
from src.intelligence.perception.vision import (
    BuffaloSDetector, FaceDetection, FaceObservation, FacePerception, FacePerceptionConfig,
)
from src.intelligence.perception.vision.face_recognition import (
    FaceRecognitionConfig, FaceRecognizer, PersonStore,
)
from src.intelligence.perception.vision.face_recognition.model import REFERENCE, aligned
from src.intelligence.perception.vision.face_recognition.worker import match


class RecognitionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.config = replace(FaceRecognitionConfig.from_yaml(), persons_dir=str(self.root / "people"))
        self.store = PersonStore(self.config)
        self.photo = self.root / "本人.jpg"
        self.photo.write_bytes(b"test")
        self.encoder = Mock(fingerprint="fake-v1")
        self.encoder.photo.return_value = [1, 0]
        self.encoder.encode.return_value = np.array([1., 0.])
        conf = patch.object(FaceRecognitionConfig, "from_yaml", return_value=self.config)
        conf.start()
        self.addCleanup(conf.stop)

    def register(self):
        self.store.register("tian", [self.photo], self.encoder, name="田", salutation="田老师")

    def test_local_cli_lifecycle_and_cache(self):
        def cli(*args):
            parsed = build_parser().parse_args(["person", *args])
            return dispatch(SimpleNamespace(args=parsed)).data
        with patch.object(person, "Encoder", return_value=self.encoder):
            cli("add", "tian", "--name", "田", "--salutation", "田老师", "--photo", str(self.photo))
            rev = self.store.revision()
            self.assertEqual(cli("list")[0]["salutation"], "田老师")
            cli("reload")
            self.assertNotEqual(rev, self.store.revision())
            self.encoder.photo.assert_called_once()
            cli("add-photo", "tian", str(self.photo))
            self.assertEqual(cli("list")[0]["photos"], 2)
            self.encoder.fingerprint = "new"
            self.encoder.photo.reset_mock()
            cli("reload")
            self.assertEqual(self.encoder.photo.call_count, 2)
            cli("remove", "tian")
            self.assertEqual(cli("list"), [])
            self.assertTrue(self.photo.exists())

    def test_corrupt_cache_rebuild_and_disabled_profile(self):
        self.register()
        folder = self.store.directory("tian")
        (folder / ".features.npz").write_bytes(b"invalid")
        self.encoder.photo.reset_mock()
        self.assertIn("tian", self.store.gallery(self.encoder))
        self.encoder.photo.assert_called_once()
        profile = folder / "profile.yaml"
        profile.write_text(profile.read_text(encoding="utf8").replace(
            "enabled: true", "enabled: false"), encoding="utf8")
        self.assertFalse(self.store.gallery(self.encoder))
        self.greet()
        self.frames(6, "tian")
        self.assertEqual(self.output.greet.call_args.args[1], "您好，很高兴见到您！")

    def test_reload_invalidates_old_gallery_after_missing_photo(self):
        self.register()
        rev = self.store.revision()
        (self.store.directory("tian") / "01.jpg").unlink()
        args = build_parser().parse_args(["person", "reload"])
        with patch.object(person, "Encoder", return_value=self.encoder), self.assertRaises(ValueError):
            dispatch(SimpleNamespace(args=args))
        self.assertNotEqual(rev, self.store.revision())

    def test_invalid_settings(self):
        for values in ({"identity": {"wait_seconds": -1}},
                       {"speech": {"known_greetings": ["{name}"]}},
                       {"identity": {"enabled": "false"}}):
            with self.assertRaises(ValueError):
                overlay(AutoGreetConfig(), values)

    def test_reject_unsafe_or_mixed_enrollment(self):
        with self.assertRaises(ValueError):
            self.store.remove("../test")
        self.encoder.photo.side_effect = [[1, 0], [0, 1]]
        with self.assertRaises(ValueError):
            self.store.register("a", [self.photo] * 2, self.encoder, name="a", salutation="a")
        self.assertFalse(self.store.root.exists())

    def test_ambiguous_or_low_scores_are_unknown(self):
        v = np.array([1., 0.])
        self.assertEqual(match(v, {"t": v}, self.config), "t")
        self.assertFalse(match(v, {"t": v, "b": np.array([.96, .28])}, self.config))
        self.assertFalse(match(v, {"t": np.array([.1, .99])}, self.config))

    def test_scrfd_points_preserve_original_detector_api(self):
        detector = object.__new__(BuffaloSDetector)
        detector.input_width = detector.input_height = 32
        detector.top_k, detector.score_threshold = 10, .5
        detector._session, detector._input_name = Mock(), "in"
        scores = [np.zeros(n) for n in (16, 4, 1)]
        scores[0][5] = .9
        boxes = [np.ones((len(s), 4)) for s in scores]
        points = [np.zeros((len(s), 10)) for s in scores]
        points[0][5, 0] = .5
        detector._session.run.return_value = scores + boxes + points
        image = np.zeros((64, 64, 3), np.uint8)
        row, = detector.detect_with_landmarks(image)
        self.assertEqual(row[5][0], (24., 16.))
        self.assertEqual(detector.detect(image), (row[:5],))
        face = np.arange(112 * 112 * 3).reshape(112, 112, 3).astype("uint8")
        np.testing.assert_array_equal(aligned(face, REFERENCE), face)

    def test_resized_frame_landmarks_in_original_coordinates(self):
        detector = Mock()
        detector.detect_with_landmarks.return_value = [(100, 60, 60, 80, .9, ((120, 70),) * 5)]
        perception = FacePerception(Mock(state="READY"), FacePerceptionConfig(
            backend="buffalo_s", confirm_hits=1, detection_width=320, detection_height=240),
            detector=detector)
        perception.start()
        self.addCleanup(perception.close)
        perception._on_frame(SimpleNamespace(timestamp=time.time(), monotonic_time=1., sequence=1,
                                             image=np.zeros((480, 640, 3), np.uint8)))
        self.assertEqual(perception._latest.target.landmarks[0], (240, 140))
        self.assertFalse(perception._latest.target.identity_pending)

    def test_defaults_keep_confirmation_and_raise_sampling_cap(self):
        self.assertEqual(self.config.max_recognition_hz, 8)
        self.assertEqual(self.config.confirm_hits, 3)
        self.assertEqual(self.config.similarity_threshold, .5)

    def test_confirm_switch_and_live_removal(self):
        self.register()
        worker = FaceRecognizer(self.config, None, encoder=self.encoder)
        self.addCleanup(worker.close)
        done = threading.Event()
        # Submit a barrier through the same queue to observe completed inference.
        sub = worker._jobs._subscriptions[0]
        original = sub.callback
        def process(job):
            original(job)
            if job is not None:
                done.set()
        sub.callback = process
        def frame(t, track=1):
            target = FaceDetection(track, (0, 0, 100, 120), .9, t, 1, 640, 480,
                                   landmarks=((5, 5),) * 5)
            return worker.observe(SimpleNamespace(monotonic_time=t, image=None), target)
        for i in range(3):
            done.clear()
            self.assertEqual(frame(1 + i * .3).person_id, "")
            self.assertTrue(done.wait(2))
        self.assertEqual(frame(1.65).person_id, "tian")
        self.assertEqual(frame(1.7, 2).person_id, "")
        self.store.remove("tian")
        done.clear()
        frame(2, 2)
        self.assertTrue(done.wait(2))
        self.assertFalse(frame(2.05, 2).identity_pending)

    def greet(self, identity=None):
        self.now = 0.
        self.output = Mock()
        self.output.block_reason.return_value = ""
        self.output.greet.return_value = ""
        config = overlay(AutoGreetConfig.from_yaml(), {
            "speech": {"random": False}, "policy": {"cooldown_seconds": 0},
            "identity": identity or {},
        })
        self.robot = AutoGreet(Mock(), self.output, config, clock=lambda: self.now)
        self.robot.start()
        self.addCleanup(self.robot.close)

    def frames(self, count, key="", pending=False, absent=False):
        for _ in range(count):
            self.now += .25
            seq = int(self.now * 4)
            face = None if absent else FaceDetection(1, (260, 100, 120, 120), .9, time.time(),
                                                     seq, 640, 480, person_id=key, identity_pending=pending)
            self.robot._on_observation(FaceObservation((face,) if face else (), face,
                                                       time.time(), self.now, seq))

    def test_greeting_waits_then_names_and_suppresses_repeat_visit(self):
        self.register()
        self.greet()
        self.frames(7, pending=True)
        self.output.greet.assert_not_called()
        self.frames(2, "tian")
        self.assertEqual(self.output.greet.call_args.args[1], "田老师，您好！")
        self.frames(22, absent=True)
        self.frames(8, "tian")
        self.output.greet.assert_called_once()
        self.assertEqual(self.robot.get_status().last_skip_reason, "person_cooldown")

    def test_timing_tracks_identity_and_does_not_log_name(self):
        self.register()
        self.greet()
        with self.assertLogs("src.intelligence.behavior.auto_greet.behavior", level="INFO") as logs:
            self.frames(2, pending=True)
            self.frames(6, "tian")
        lines = [s for s in logs.output if "[GREET_TIMING]" in s]
        self.assertEqual(len(lines), 1)
        self.assertIn("area_to_dispatch_ms=750.0", lines[0])
        self.assertIn("identity_to_dispatch_ms=250.0", lines[0])
        self.assertNotIn("田老师", lines[0])
        self.assertNotIn("tian", lines[0])

    def test_timeout_falls_back_without_repeating(self):
        self.greet()
        self.frames(13, pending=True)
        self.frames(8, "tian")
        self.output.greet.assert_called_once()
        self.assertEqual(self.output.greet.call_args.args[1], "您好，很高兴见到您！")

    def test_known_only_skips_unresolvable_id(self):
        self.greet({"greet_unknown": False})
        self.frames(7, "missing")
        self.output.greet.assert_not_called()

    def test_disabled_identity_uses_generic_greeting(self):
        self.register()
        self.greet({"enabled": False})
        self.frames(6, "tian")
        self.assertEqual(self.output.greet.call_args.args[1], "您好，很高兴见到您！")
