import json
from pathlib import Path
import sys
import threading
import time
import unittest

import numpy as np


ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT / "src",):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from capabilities.motion import JointTarget
from intelligence.behavior.face_follow.ros2_adapters import (
    RosFacePerceptionSource,
    RosMotionClient,
    RosVisionSource,
)
from intelligence.perception.vision import FaceDetection, FaceObservation


class Stamp:
    sec = 1
    nanosec = 500_000_000


class Header:
    stamp = Stamp()


class Logger:
    def error(self, _):
        pass


class Publisher:
    def __init__(self):
        self.messages = []

    def publish(self, message):
        self.messages.append(message)


class Future:
    def __init__(self, result):
        self._result = result

    def add_done_callback(self, callback):
        callback(self)

    def exception(self):
        return None

    def result(self):
        return self._result


class Client:
    def __init__(self, response):
        self.response = response

    def wait_for_service(self, timeout_sec):
        return timeout_sec > 0

    def call_async(self, _):
        return Future(self.response)


class Node:
    def __init__(self, response=None):
        self.publisher = Publisher()
        self.response = response
        self.subscriptions = []
        self.publisher_topics = []

    def create_publisher(self, _, topic, __):
        self.publisher_topics.append(topic)
        return self.publisher

    def create_subscription(self, _, __, callback, ___):
        self.subscriptions.append(callback)
        return callback

    def create_client(self, *_):
        return Client(self.response)

    def destroy_subscription(self, _):
        pass

    def destroy_publisher(self, _):
        pass

    def destroy_client(self, _):
        pass

    def get_logger(self):
        return Logger()


class Image:
    header = Header()
    height = 2
    width = 2
    step = 6
    encoding = "bgr8"
    data = bytes(range(12))


class JointState:
    header = Header()
    name = ["head_yaw", "head_pitch"]
    position = [0.1, -0.2]


class JointCommand:
    def __init__(self):
        self.names = []
        self.positions = []
        self.velocities = []


class GetCapabilities:
    class Request:
        pass


class Response:
    success = True
    message = ""
    json = json.dumps({"joints": [
        {"name": "head_yaw", "min_position": -1, "max_position": 1,
         "max_velocity": 2},
        {"name": "head_pitch", "min_position": -0.5, "max_position": 0.5,
         "max_velocity": 1},
        {"name": "left_arm_swing", "min_position": -1, "max_position": 1,
         "max_velocity": 2},
    ]})


class RosAdaptersTests(unittest.TestCase):
    def test_vision_source_publishes_bgr_frame_without_hardware(self):
        source = RosVisionSource(Node(), Image, object())
        source.start()
        received = []
        ready = threading.Event()
        subscription = source.subscribe_frames(
            lambda frame: (received.append(frame), ready.set())
        )
        source._receive(Image())
        self.assertTrue(ready.wait(1))
        self.assertEqual(received[0].image.shape, (2, 2, 3))
        self.assertTrue(np.array_equal(received[0].image.ravel(), np.arange(12)))
        subscription.close()
        source.close()

    def test_face_source_delivers_lightweight_observation_without_image(self):
        node = Node()
        native = FaceObservation(
            (), None, 1.5, time.monotonic(), 7
        )
        source = RosFacePerceptionSource(
            node, object, object(), lambda _: native
        )
        source.start()
        received = []
        ready = threading.Event()
        subscription = source.subscribe(
            lambda observation: (received.append(observation), ready.set())
        )
        source._receive(object())
        self.assertTrue(source._observation_ready.wait(1))
        self.assertTrue(ready.wait(1))
        self.assertIs(received[0], native)
        self.assertEqual(source.get_status()["frame_sequence"], 7)
        subscription.close()
        source.close()

    def test_motion_client_uses_ros_feedback_and_command_topic(self):
        node = Node(Response())
        motion = RosMotionClient(
            node, JointState, JointCommand, GetCapabilities
        )
        motion._receive_joints(JointState())
        motion.start()
        self.assertEqual(
            [item.name for item in motion.get_capabilities()],
            ["head_yaw", "head_pitch"],
        )
        motion.set_positions([JointTarget("head_yaw", 0.2, 0.5)])
        self.assertIn("motion/head/cmd_stream", node.publisher_topics)
        self.assertEqual(node.publisher.messages[-1].names, ["head_yaw"])
        self.assertEqual(node.publisher.messages[-1].positions, [0.2])
        motion.close()

    def test_example_does_not_construct_native_hardware_capabilities(self):
        source = (
            ROOT / "src" / "intelligence" / "behavior" / "face_follow" /
            "face_follow.py"
        ).read_text(encoding="utf-8")
        self.assertNotIn("Vision(", source)
        self.assertNotIn("Motion(", source)
        self.assertIn("RosFacePerceptionSource", source)
        self.assertNotIn("RosVisionSource", source)
        self.assertNotIn("FacePerception(", source)
        self.assertIn("RosMotionClient", source)


if __name__ == "__main__":
    unittest.main()
