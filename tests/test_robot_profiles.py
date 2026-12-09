import math
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from capabilities._support import config_path  # noqa: E402
from capabilities.vision.api import VisionConfig  # noqa: E402
from capabilities.audio.api import AudioConfig  # noqa: E402
from capabilities.motion.api import MotionConfig  # noqa: E402
from intelligence.speech.api import SpeechConfig  # noqa: E402


class RobotProfileTests(unittest.TestCase):
    def test_legacy_voice_module_and_config_are_removed(self):
        self.assertFalse((ROOT / "src" / "capabilities" / "voice").exists())
        self.assertFalse((ROOT / "configs" / "voice").exists())

    def test_active_profile_resolves_all_profile_specific_configs(self):
        import yaml

        selector = yaml.safe_load((ROOT / "configs" / "robot.yaml").read_text(encoding="utf-8"))
        profile = selector["profile"]
        self.assertIn(profile, {"N2601", "M2601"})
        self.assertEqual(config_path("audio").name, f"{profile}.yaml")
        self.assertEqual(config_path("vision").name, f"{profile}.yaml")
        self.assertEqual(config_path("input").name, f"{profile}.yaml")
        self.assertEqual(config_path("motion").name, f"{profile}.yaml")
        self.assertEqual(config_path("display").name, "config.yaml")
        self.assertEqual(config_path("speech").name, "config.yaml")

    def test_motion_degree_values_are_converted_to_radians(self):
        config = MotionConfig.from_yaml(ROOT / "configs" / "capabilities" / "motion" / "N2601.yaml")
        joints = {joint.name: joint for joint in config.joints}
        self.assertEqual(len(joints), 6)
        self.assertAlmostEqual(math.degrees(joints["head_pitch"].min_position), -35)
        self.assertAlmostEqual(math.degrees(joints["head_pitch"].max_position), 28)
        self.assertAlmostEqual(math.degrees(joints["head_yaw"].max_velocity), 68.75)
        self.assertAlmostEqual(math.degrees(joints["head_pitch"].max_velocity), 85.94)
        self.assertAlmostEqual(math.degrees(joints["left_arm_swing"].max_velocity), 171.89)
        self.assertAlmostEqual(math.degrees(joints["left_arm_point"].home_position), 0)
        self.assertAlmostEqual(math.degrees(config.settle_delta), 0.2)
        self.assertEqual(config.arrival_policy, "warn")

    def test_m2601_uses_vision_zero_and_one_dof_arms(self):
        vision = VisionConfig.from_yaml(ROOT / "configs" / "capabilities" / "vision" / "M2601.yaml")
        motion = MotionConfig.from_yaml(ROOT / "configs" / "capabilities" / "motion" / "M2601.yaml")
        names = {joint.name for joint in motion.joints}
        self.assertEqual(vision.device, 0)
        self.assertEqual(vision.backend, "v4l2")
        self.assertEqual(
            names,
            {"head_yaw", "head_pitch", "left_arm_swing", "right_arm_swing"},
        )
        self.assertNotIn("left_arm_point", names)
        self.assertNotIn("right_arm_point", names)

    def test_m2601_profile_references_its_module_configs(self):
        import yaml

        profile = yaml.safe_load(
            (ROOT / "configs" / "profiles" / "M2601.yaml").read_text(encoding="utf-8")
        )
        self.assertEqual(profile["series"], "M")
        self.assertEqual(profile["capabilities"]["vision_type"], "standard")
        self.assertEqual(profile["capabilities"]["rgb_camera_device"], 0)
        self.assertEqual(profile["capabilities"]["left_arm_dof"], 1)
        self.assertEqual(profile["capabilities"]["right_arm_dof"], 1)
        for module in ("audio", "vision", "input", "motion", "display", "speech"):
            path = (ROOT / "configs" / "profiles" / profile["configs"][module]).resolve()
            self.assertTrue(path.is_file(), f"Missing {module} config: {path}")

    def test_voice_identity_has_one_configuration_source(self):
        import yaml

        speech = yaml.safe_load(
            (ROOT / "configs" / "intelligence" / "speech" / "config.yaml").read_text(encoding="utf-8")
        )
        tts = yaml.safe_load(
            (ROOT / "configs" / "intelligence" / "speech" / "tts.yaml").read_text(encoding="utf-8")
        )
        self.assertEqual(speech["voice"], "zf_001")
        self.assertEqual(len(speech["voices"]), 10)
        self.assertNotIn("voice", tts)
        self.assertNotIn("voices", tts)

    def test_split_audio_and_speech_configs_are_independently_loadable(self):
        audio = AudioConfig.from_yaml(ROOT / "configs" / "capabilities" / "audio" / "N2601.yaml")
        speech = SpeechConfig.from_yaml(ROOT / "configs" / "intelligence" / "speech" / "config.yaml")
        self.assertTrue(audio.capture_enabled)
        self.assertEqual(audio.sample_rate, 16000)
        self.assertTrue(speech.enable_asr)
        self.assertTrue(speech.enable_tts)
        self.assertEqual(speech.voice, "zf_001")
        self.assertEqual(len(speech.voices), 10)

    def test_degree_and_radian_fields_cannot_be_mixed(self):
        path = ROOT / "tests" / "_invalid_motion_units.yaml"
        try:
            path.write_text(
                "joints:\n"
                "- name: head_yaw\n"
                "  servo_id: 1\n"
                "  min_position: -1\n"
                "  min_position_deg: -10\n"
                "  max_position_deg: 10\n"
                "  max_velocity_deg_s: 10\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "Use only"):
                MotionConfig.from_yaml(path)
        finally:
            path.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
