import json
import logging
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from capabilities.speech.asr.engine import ASREngine, _FunASRNoiseFilter


class FakeModel:
    def __init__(self): self.calls = []
    def generate(self, **kwargs):
        self.calls.append(kwargs)
        return [{"text": "测试"}]


class ASREngineNoiseTests(unittest.TestCase):
    def test_progress_is_disabled_at_model_and_generate_levels(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, required in {
                "asr": ("config.yaml", "configuration.json", "model.pt", "tokens.json", "seg_dict", "am.mvn"),
                "vad": ("config.yaml", "configuration.json", "model.pt", "am.mvn"),
            }.items():
                folder = root / name; folder.mkdir()
                for filename in required:
                    (folder / filename).write_text("{}" if filename == "configuration.json" else "")
            created = {}
            def factory(**kwargs):
                created.update(kwargs)
                created["model"] = FakeModel()
                return created["model"]
            engine = ASREngine(root, "asr", "vad", device="cpu", model_factory=factory)
            self.assertTrue(created["disable_pbar"])
            self.assertEqual(engine.recognize([0.], ["小算算"]), "测试")
            self.assertTrue(created["model"].calls[0]["disable_pbar"])

    def test_filter_only_removes_known_funasr_noise(self):
        filter_ = _FunASRNoiseFilter()
        noisy = logging.LogRecord("root", logging.INFO, "", 0, "Hotword list: %s", (["x"],), None)
        important = logging.LogRecord("root", logging.ERROR, "", 0, "ASR worker failed", (), None)
        self.assertFalse(filter_.filter(noisy))
        self.assertTrue(filter_.filter(important))


if __name__ == "__main__":
    unittest.main()
