"""Hardware-free checks for face perception, tracking and head following."""

import math
from pathlib import Path
import sys
import threading
import time
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from capabilities._support import Events
from capabilities.motion import JointCapability, JointStatus
from capabilities.types import Result
from capabilities.vision import VisionFrame
from intelligence.behavior.face_follow import FaceFollow, FaceFollowConfig
from intelligence.perception.vision import (
    FaceDetection,
    FaceObservation,
    FacePerception,
    FacePerceptionConfig,
    FaceTracker,
)
from intelligence.perception.vision.face_detection import (
    BuffaloSDetector,
    YuNetONNXDetector,
)


class FakeVision:
    state = "READY"

    def __init__(self):
        self.frames = Events()

    def subscribe_frames(self, callback, capacity=1):
        return self.frames.subscribe(callback, capacity)

    def emit(self, frame):
        self.frames.publish(frame)


class FakeDetector:
    def __init__(self, detections):
        self.detections = detections
        self.image_shapes = []

    def detect(self, image):
        self.image_shapes.append(image.shape)
        return self.detections


class FakePerception:
    state = "READY"

    def __init__(self):
        self.events = Events()

    def subscribe(self, callback, capacity=1):
        return self.events.subscribe(callback, capacity)

    def emit(self, observation):
        self.events.publish(observation)


class FakeMotion:
    state = "READY"

    def __init__(self):
        self.positions = {"head_yaw": 0.0, "head_pitch": 0.0}
        self.commands = []
        self.capabilities = (
            JointCapability("head_yaw", math.radians(-50), math.radians(50), math.radians(70)),
            JointCapability("head_pitch", math.radians(-35), math.radians(28), math.radians(60)),
        )

    def get_capabilities(self):
        return self.capabilities

    def get_status(self):
        return tuple(JointStatus(name, position, math.nan, "IDLE", True, time.time())
                     for name, position in self.positions.items())

    def set_positions(self, targets):
        targets = tuple(targets)
        self.commands.append(targets)
        for target in targets:
            self.positions[target.name] = target.position
        return Result()


def observation(target, now, sequence=1):
    faces = (target,) if target else ()
    return FaceObservation(faces, target, time.time(), now, sequence)


class FaceTrackingTests(unittest.TestCase):
    def test_face_config_accepts_buffalo_backend(self):
        config = FacePerceptionConfig(backend="buffalo_s")
        self.assertTrue(config.buffalo_model_file.endswith("det_500m.onnx"))

    def test_yunet_decoder_matches_opencv_reference_shape(self):
        model = (ROOT / "src/intelligence/perception/vision/face_detection/models/"
                 "face_detection_yunet_2023mar.onnx")
        if not model.is_file():
            self.skipTest("YuNet model is distributed outside Git")
        detector = YuNetONNXDetector(
            model_file=model,
            providers=("CPUExecutionProvider",),
            require_gpu=False,
            score_threshold=.7,
        )
        # A blank frame is a deterministic smoke test for model I/O and decoding.
        self.assertEqual(detector.detect(np.zeros((480, 640, 3), dtype=np.uint8)), ())
        self.assertEqual(detector.providers[0], "CPUExecutionProvider")

    def test_gpu_requirement_rejects_cpu_only_runtime(self):
        model = (ROOT / "src/intelligence/perception/vision/face_detection/models/"
                 "face_detection_yunet_2023mar.onnx")
        if not model.is_file():
            self.skipTest("YuNet model is distributed outside Git")
        import onnxruntime as ort
        if "CUDAExecutionProvider" in ort.get_available_providers():
            self.skipTest("Test process has CUDA available")
        with self.assertRaisesRegex(RuntimeError, "CUDAExecutionProvider"):
            YuNetONNXDetector(model_file=model, require_gpu=True)

    def test_tracker_confirms_and_preserves_target_id(self):
        tracker = FaceTracker(confirm_hits=2, smoothing_alpha=1)
        first, target = tracker.update(
            ((100, 100, 80, 80, .9),), timestamp=1, frame_sequence=1,
            image_width=640, image_height=480,
        )
        self.assertFalse(first[0].confirmed)
        self.assertIsNone(target)
        second, target = tracker.update(
            ((104, 100, 80, 80, .9),), timestamp=2, frame_sequence=2,
            image_width=640, image_height=480,
        )
        self.assertTrue(second[0].confirmed)
        self.assertEqual(target.track_id, first[0].track_id)

        _, retained = tracker.update(
            ((108, 100, 80, 80, .9), (400, 80, 160, 160, .95)),
            timestamp=3, frame_sequence=3, image_width=640, image_height=480,
        )
        self.assertEqual(retained.track_id, target.track_id)

        _, missing = tracker.update(
            ((400, 80, 160, 160, .95),), timestamp=4, frame_sequence=4,
            image_width=640, image_height=480,
        )
        self.assertIsNone(missing, "Do not switch person during a short target miss")

    def test_nearest_center_policy_matches_legacy_target_selection(self):
        tracker = FaceTracker(
            confirm_hits=1, smoothing_alpha=1, target_policy="nearest_center"
        )
        faces, target = tracker.update(
            ((20, 60, 200, 200, .99), (290, 190, 60, 80, .8)),
            timestamp=1, frame_sequence=1, image_width=640, image_height=480,
        )
        self.assertEqual(len(faces), 2)
        self.assertEqual(target.bbox, (290.0, 190.0, 60.0, 80.0))

    def test_perception_consumes_existing_vision_without_opening_device(self):
        vision = FakeVision()
        config = FacePerceptionConfig(confirm_hits=1, max_detection_hz=30)
        detector = FakeDetector(((50, 40, 40, 50, .9),))
        service = FacePerception(vision, config, detector=detector)
        delivered = threading.Event()
        received = []
        service.start()
        subscription = service.subscribe(
            lambda item: (received.append(item), delivered.set())
        )
        try:
            now = time.monotonic()
            image = np.zeros((480, 640, 3), dtype=np.uint8)
            vision.emit(VisionFrame(1, time.time(), now, image))
            self.assertTrue(delivered.wait(1))
            self.assertEqual(received[0].target.track_id, 1)
            self.assertEqual(detector.image_shapes, [(240, 320, 3)])
            self.assertEqual(received[0].target.bbox, (100.0, 80.0, 80.0, 100.0))
            self.assertEqual(service.get_status()["faces"], 1)
            self.assertEqual(service.get_status()["detection_size"], (320, 240))
        finally:
            subscription.close()
            service.close()
            vision.frames.close()

    def test_detection_size_requires_positive_integers(self):
        for values in ((0, 240), (320, -1), (320.0, 240)):
            with self.subTest(values=values), self.assertRaises(ValueError):
                FacePerceptionConfig(
                    detection_width=values[0], detection_height=values[1]
                )


class FaceFollowTests(unittest.TestCase):
    def setUp(self):
        self.perception = FakePerception()
        self.motion = FakeMotion()
        self.config = FaceFollowConfig(
            update_hz=.2,
            dead_zone_x=.02,
            dead_zone_y=.02,
            command_smoothing_alpha=1,
            command_epsilon_deg=.1,
            lost_hold_seconds=1,
            return_home_seconds=5,
        )
        self.follow = FaceFollow(self.perception, self.motion, self.config)
        self.follow.start()

    def tearDown(self):
        self.follow.close()
        self.perception.events.close()

    def test_face_right_generates_bounded_yaw_command(self):
        now = time.monotonic()
        target = FaceDetection(
            7, (480, 200, 64, 80), .95, time.time(), 1, 640, 480
        )
        self.follow._on_observation(observation(target, now))
        self.follow._step(now)
        command = self.motion.commands[-1]
        yaw = next(item for item in command if item.name == "head_yaw")
        self.assertAlmostEqual(math.degrees(yaw.position), 7.5, places=3)
        self.assertEqual(self.follow.get_status().state, "TRACKING")
        self.follow._step(now + .05)
        self.assertEqual(len(self.motion.commands), 1, "One frame must issue at most one command")

    def test_center_dead_zone_does_not_move(self):
        now = time.monotonic()
        target = FaceDetection(
            1, (288, 200, 64, 80), .9, time.time(), 1, 640, 480
        )
        self.follow._on_observation(observation(target, now))
        self.follow._step(now)
        self.assertEqual(self.motion.commands, [])

    def test_legacy_dead_zone_moves_just_outside_two_percent(self):
        now = time.monotonic()
        target = FaceDetection(
            1, (311, 200, 64, 80), .9, time.time(), 1, 640, 480
        )
        self.follow._on_observation(observation(target, now))
        self.follow._step(now)
        self.assertTrue(self.motion.commands)

    def test_lost_target_returns_home_only_once(self):
        base = time.monotonic()
        self.motion.positions["head_yaw"] = math.radians(20)
        self.follow._last_seen = base
        self.follow._on_observation(observation(None, base + 1, 2))
        self.follow._step(base + 6)
        self.assertEqual(len(self.motion.commands), 1)
        self.assertAlmostEqual(self.motion.commands[0][0].position, 0)
        self.follow._step(base + 7)
        self.assertEqual(len(self.motion.commands), 1)

    def test_pause_prevents_commands_until_resumed(self):
        now = time.monotonic()
        target = FaceDetection(
            3, (480, 200, 64, 80), .9, time.time(), 1, 640, 480
        )
        self.follow._on_observation(observation(target, now))
        self.follow.pause("gesture")
        self.follow._step(now)
        self.assertEqual(self.motion.commands, [])
        self.follow.resume("gesture")
        self.follow._step(now)
        self.assertTrue(self.motion.commands)


if __name__ == "__main__":
    unittest.main()
