"""Architecture guardrails for capabilities, intelligence and agent packages."""

from importlib import import_module
from pathlib import Path
import sys
import threading
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from capabilities import Audio, Display, Input, Motion, Vision
from intelligence import FaceFollow, FacePerception, Speech
from runtime import Event, EventBus, ServiceManager


class ArchitectureLayoutTests(unittest.TestCase):
    def test_agent_packages_and_config(self):
        for name in ("context", "reasoning", "planning", "executive",
                     "memory", "knowledge", "skills", "models"):
            with self.subTest(module=name):
                module = import_module(f"agent.{name}")
                self.assertEqual(Path(module.__file__).resolve(),
                                 ROOT / "src" / "agent" / name / "__init__.py")
        config = ROOT / "configs" / "agent" / "config.yaml"
        self.assertIsInstance(yaml.safe_load(config.read_text(encoding="utf-8")), dict)

    def test_high_rate_diagnostics_are_debug_level(self):
        face_entry = (
            ROOT / "src/intelligence/behavior/face_follow/face_follow.py"
        ).read_text(encoding="utf-8")
        motion = (ROOT / "src/capabilities/motion/api.py").read_text(
            encoding="utf-8"
        )
        self.assertIn('logging.debug(\n                "perception=%s follow=%s"', face_entry)
        self.assertNotIn('log.info("[MOTION_COMMAND]', motion)
        self.assertNotIn('log.info("[MOTION_PROGRESS]', motion)
        self.assertNotIn('log.info("[MOTION_REACHED]', motion)
        self.assertTrue((ROOT / "doc/日志输出规范_20261209.md").is_file())

    def test_public_layers_export_the_expected_services(self):
        self.assertTrue(all((Audio, Display, Input, Motion, Vision)))
        self.assertIsNotNone(Speech)
        self.assertIsNotNone(FacePerception)
        self.assertIsNotNone(FaceFollow)
        self.assertIsNotNone(ServiceManager)

        import capabilities

        self.assertFalse(hasattr(capabilities, "Speech"))

    def test_legacy_module_directories_are_absent(self):
        for relative in (
            "src/capabilities/camera",
            "src/capabilities/screen",
            "src/capabilities/speech",
            "src/capabilities/drivers",
            "src/intelligence/vision",
            "src/intelligence/audition",
            "src/intelligence/multimodal",
            "src/intelligence/context",
            "src/intelligence/reasoning",
            "configs/camera",
            "configs/screen",
            "configs/speech",
        ):
            self.assertFalse((ROOT / relative).exists(), relative)

        self.assertTrue((ROOT / "src/capabilities/motion/drivers/servo/bus.py").is_file())
        self.assertTrue((ROOT / "src/intelligence/perception/vision/api.py").is_file())
        self.assertTrue((ROOT / "src/intelligence/behavior/face_follow/behavior.py").is_file())

    def test_profiles_reference_layered_configuration(self):
        for model in ("N2601", "M2601"):
            profile = yaml.safe_load(
                (ROOT / "configs" / "profiles" / f"{model}.yaml").read_text(
                    encoding="utf-8"
                )
            )
            configs = profile["configs"]
            self.assertIn("../capabilities/", configs["vision"])
            self.assertIn("../capabilities/", configs["display"])
            self.assertIn("../intelligence/", configs["speech"])

    def test_event_bus_delivers_semantic_event(self):
        bus = EventBus()
        received = []
        delivered = threading.Event()
        subscription = bus.subscribe(lambda event: (received.append(event), delivered.set()))
        event = Event("person.entered", "intelligence.perception.vision", {"track_id": 7})
        try:
            bus.publish(event)
            self.assertTrue(delivered.wait(1))
            self.assertEqual(received, [event])
        finally:
            subscription.close()
            bus.close()

    def test_event_rejects_invalid_confidence(self):
        with self.assertRaises(ValueError):
            Event("speech.recognized", "intelligence.speech", confidence=1.1)


if __name__ == "__main__":
    unittest.main()
