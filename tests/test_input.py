from pathlib import Path
import queue
import sys
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from capabilities.input import Input, InputConfig  # noqa: E402
from capabilities.input.sources import RawKeyEvent  # noqa: E402
from capabilities.types import CapabilityError, Code  # noqa: E402


def until(predicate, timeout=1):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(.005)
    raise AssertionError("Condition did not become true")


class FakeInputSource:
    source_name = "keyboard"
    device_path = "/dev/input/fake"
    device_name = "Fake USB Keyboard"

    def __init__(self):
        self.events = queue.Queue()
        self.closed = False

    def read_event(self, timeout):
        try:
            return self.events.get(timeout=timeout)
        except queue.Empty:
            return None

    def close(self):
        self.closed = True


class InputTests(unittest.TestCase):
    def setUp(self):
        self.source = FakeInputSource()
        self.config = InputConfig(
            device_path="/dev/input/fake",
            controls={"KEY_ENTER": "enter", "KEY_SPACE": "space"},
            debounce_ms=80,
            long_press_ms=500,
            reconnect_interval=.05,
        )
        self.input = Input(self.config, source_factory=lambda _: self.source)
        self.input.start()
        self.received = []
        self.subscription = self.input.subscribe_events(self.received.append)

    def tearDown(self):
        self.subscription.close()
        self.input.close()

    def emit(self, code, kind, mono):
        self.source.events.put(RawKeyEvent(code, kind, 1000 + mono, mono))

    def test_enter_is_a_physical_name_not_an_application_action(self):
        self.emit("KEY_ENTER", "pressed", 10)
        self.emit("KEY_ENTER", "released", 10.1)
        until(lambda: len(self.received) == 3)
        self.assertEqual([event.input_id for event in self.received], ["enter"] * 3)
        self.assertEqual([event.event_type for event in self.received],
                         ["pressed", "released", "short_press"])
        self.assertAlmostEqual(self.received[-1].duration_ms, 100)

    def test_long_press_and_repeat_suppression(self):
        self.emit("KEY_SPACE", "pressed", 20)
        self.emit("KEY_SPACE", "repeat", 20.2)
        self.emit("KEY_SPACE", "released", 20.8)
        until(lambda: len(self.received) == 3)
        self.assertEqual([event.event_type for event in self.received],
                         ["pressed", "released", "long_press"])
        self.assertAlmostEqual(self.received[-1].duration_ms, 800)

    def test_unknown_keys_are_ignored(self):
        self.emit("KEY_A", "pressed", 30)
        until(lambda: self.input.get_status()["ignored_event_count"] == 1)
        self.assertEqual(self.received, [])

    def test_duplicate_press_and_debounce_are_ignored(self):
        self.emit("KEY_ENTER", "pressed", 40)
        self.emit("KEY_ENTER", "pressed", 40.01)
        self.emit("KEY_ENTER", "released", 40.02)
        self.emit("KEY_ENTER", "pressed", 40.04)
        until(lambda: len(self.received) == 3)
        self.assertEqual([event.event_type for event in self.received],
                         ["pressed", "released", "short_press"])

    def test_status_and_capabilities(self):
        status = self.input.get_status()
        self.assertEqual(status["state"], "READY")
        self.assertEqual(status["device_name"], "Fake USB Keyboard")
        capabilities = self.input.get_capabilities()
        self.assertEqual(capabilities["inputs"], ("enter", "space"))
        self.assertIn("pressed", capabilities["event_types"])

    def test_same_config_cannot_open_twice(self):
        other = Input(self.config, source_factory=lambda _: FakeInputSource())
        with self.assertRaises(CapabilityError) as error:
            other.start()
        self.assertEqual(error.exception.code, Code.BUSY)


class InputConfigTests(unittest.TestCase):
    def test_profile_config_uses_key_names(self):
        config = InputConfig.from_yaml(ROOT / "configs" / "capabilities" / "input" / "N2601.yaml")
        self.assertTrue(config.keyboard_only)
        self.assertIsNone(config.device_path)
        self.assertIsNone(config.name_contains)
        self.assertEqual(config.controls["KEY_ENTER"], "enter")
        self.assertEqual(config.controls["KEY_KPENTER"], "keypad_enter")

    def test_action_name_is_not_required_by_input_module(self):
        config = InputConfig(controls={"KEY_F1": "f1"})
        self.assertEqual(config.controls, {"KEY_F1": "f1"})

    def test_invalid_linux_key_code_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Invalid Linux key code"):
            InputConfig(controls={"ENTER": "enter"})


if __name__ == "__main__":
    unittest.main()
