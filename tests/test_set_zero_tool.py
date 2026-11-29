import io
import unittest

from tools.init_joints.set_zero import ServoTarget, configured_targets, packet, run_workflow


class FakeProtocol:
    def __init__(self, fail_release=None, fail_origin=None):
        self.fail_release = set(fail_release or ())
        self.fail_origin = set(fail_origin or ())
        self.calls = []
        self.after_origin = set()

    def read_angle(self, servo_id):
        self.calls.append(("read", servo_id))
        return 0.0 if servo_id in self.after_origin else float(servo_id) / 10

    def release(self, servo_id):
        self.calls.append(("release", servo_id))
        if servo_id in self.fail_release:
            raise RuntimeError("release failed")
        return "acknowledged"

    def set_origin(self, servo_id):
        self.calls.append(("origin", servo_id))
        if servo_id in self.fail_origin:
            raise RuntimeError("origin failed")
        self.after_origin.add(servo_id)
        return "acknowledged"


class SetZeroToolTests(unittest.TestCase):
    def test_packet_matches_fashionstar_origin_frame(self):
        self.assertEqual(packet(0x17, bytes((103, 0))).hex(" "), "12 4c 17 02 67 00 de")

    def test_releases_every_servo_before_prompt_and_origin(self):
        protocol = FakeProtocol()
        targets = (ServoTarget("head_yaw", 102), ServoTarget("head_pitch", 104))
        calls_at_prompt = []

        def prompt(_message):
            calls_at_prompt.extend(protocol.calls)
            return ""

        result = run_workflow(protocol, targets, prompt=prompt, emit=lambda *_a, **_k: None)
        self.assertEqual(result, 0)
        self.assertEqual(
            calls_at_prompt,
            [("read", 102), ("release", 102), ("read", 104), ("release", 104)],
        )
        self.assertNotIn("origin", [call[0] for call in calls_at_prompt])
        self.assertEqual([call for call in protocol.calls if call[0] == "origin"],
                         [("origin", 102), ("origin", 104)])

    def test_failed_release_is_not_given_origin(self):
        protocol = FakeProtocol(fail_release={104})
        targets = (ServoTarget("head_yaw", 102), ServoTarget("head_pitch", 104))
        result = run_workflow(protocol, targets, prompt=lambda _message: "",
                              emit=lambda *_a, **_k: None)
        self.assertEqual(result, 2)
        self.assertIn(("origin", 102), protocol.calls)
        self.assertNotIn(("origin", 104), protocol.calls)

    def test_cancel_after_release_never_sets_origin(self):
        protocol = FakeProtocol()

        def cancel(_message):
            raise KeyboardInterrupt

        result = run_workflow(protocol, (ServoTarget("head_yaw", 102),),
                              prompt=cancel, emit=lambda *_a, **_k: None)
        self.assertEqual(result, 130)
        self.assertFalse(any(call[0] == "origin" for call in protocol.calls))


if __name__ == "__main__":
    unittest.main()
