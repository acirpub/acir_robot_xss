"""Offline regression tests. No model weights, audio devices or network required."""
from importlib.util import find_spec
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from intelligence.speech.text_normalizer import abbreviation_pattern, kokoro_chunks, normalize, segments
from intelligence.speech.tts import easy_tts
from intelligence.speech.tts.english import EnglishPhonemes

SPEECH = ROOT / "configs/intelligence/speech"
NUMBERS = unittest.skipUnless(find_spec("num2words"), "requires speech dependencies")


class MultilingualTextTests(unittest.TestCase):
    def test_chinese_regression(self):
        self.assertEqual(normalize("2016年，气温−10.20℃"), "二零一六年,气温负十点二零摄氏度")
        self.assertEqual(normalize("CPU占用率12.3%"), "CPU占用率百分之十二点三")
        self.assertEqual(normalize("10.2"), "十点二")

    @NUMBERS
    def test_english_and_mixed_numbers(self):
        self.assertEqual(normalize("It is -10.20°C."), "It is minus ten point two zero degrees Celsius.")
        self.assertEqual(normalize("Battery 75%"), "Battery seventy-five percent")
        self.assertEqual(normalize("10.2", language="en"), "ten point two")
        self.assertEqual(normalize("It is 10.2 degrees，气温10.2度"),
                         "It is ten point two degrees,气温十点二度")
        self.assertEqual(normalize("Python 3.12"), "Python three point one two")
        self.assertEqual(normalize("Room 007"), "Room zero zero seven")

    def test_segments_preserve_decimal(self):
        self.assertEqual(segments("气温10.2度。It is 10.2 degrees. Hello!"),
                         ["气温10.2度。", "It is 10.2 degrees.", "Hello!"])

        self.assertEqual(segments("Hello!!! 你好？！再见。"), ["Hello!!!", "你好？！", "再见。"])

    def test_long_mixed_text_keeps_every_word(self):
        text = "这里是实验室。" + "Welcome to the laboratory " * 35 + "谢谢"
        chunks = list(kokoro_chunks(text))
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(0 < len(s) <= 140 for s in chunks))
        self.assertEqual("".join(chunks).replace(" ", ""), text.replace(" ", ""))
        self.assertEqual(sum(s.count("laboratory") for s in chunks), 35)

    def test_dictionary_matches_complete_terms_only(self):
        terms = yaml.safe_load((SPEECH / "pronunciation.yaml").read_text(encoding="utf8"))["abbreviations"]
        self.assertEqual(normalize("欢迎来到ACIR实验室，学习ROS2和ROS 2", terms=terms),
                         "欢迎来到A C I R实验室,学习R O S two和R O S two")
        self.assertEqual(normalize("BRAIN Python GPU", terms=terms), "BRAIN Python G P U")
        with self.assertRaises(ValueError):
            abbreviation_pattern({"A.*": "wrong"})

    def test_spelling_and_context(self):
        phonemes = EnglishPhonemes.__new__(EnglishPhonemes)
        phonemes._backend = lambda token: ("[" + token.text + "]", 2)
        self.assertEqual(phonemes("Welcome to A C I R lab"), "[Welcome to] ˈA [C] [I] [R] [lab]")
        self.assertEqual(phonemes("A nice day"), "[A nice day]")
        phonemes._backend = lambda token: (None, None)
        with self.assertRaises(ValueError):
            phonemes("hello")


class SynthesisTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "test.pt").touch()
        self.path = root / "tts.yaml"
        self.config = yaml.safe_load((SPEECH / "tts.yaml").read_text(encoding="utf8"))
        self.config["model_root"] = "."
        (root / "pronunciation.yaml").write_text("abbreviations:\n  LAB: L A B\n", encoding="utf8")
        self.calls = []

    def build(self, constructor):
        def tts(text, language, voice):
            self.calls.append((text, language, voice))
            return [0.4, 0.2]

        self.path.write_text(yaml.safe_dump(self.config), encoding="utf8")
        engine = SimpleNamespace(tts=tts, sample_rate=24000)
        with patch.object(easy_tts, "EnglishPhonemes", side_effect=constructor), \
             patch.object(easy_tts, "_local_chinese", return_value=engine) as local:
            adapter = easy_tts.EasyTTS(self.path)
            self.callback = local.call_args.args[2]
            return adapter

    @NUMBERS
    def test_one_voice_bank_for_both_languages(self):
        adapter = self.build(lambda accent: str.upper)
        self.assertIs(self.callback, str.upper)
        self.assertEqual(adapter.languages, ("zh", "en"))
        adapter.synthesize("欢迎来到LAB", "zf_001")
        adapter.synthesize("It is 10.2 degrees.", "zf_001")
        self.assertEqual(self.calls, [("欢迎来到L A B", "zh", "zf_001"),
                                      ("It is ten point two degrees.", "zh", "zf_001")])

    def test_disabled_or_missing_english_keeps_chinese_working(self):
        for enabled in (True, False):
            self.config["english"]["enabled"] = enabled
            if enabled:
                with self.assertLogs(easy_tts.log, level="WARNING"):
                    adapter = self.build(ImportError("missing phonemizer"))
            else:
                adapter = self.build(AssertionError())
            self.assertIsNone(self.callback)
            self.assertEqual(adapter.languages, ("zh",))
            adapter.synthesize("气温10.2度", "zf_001")
            self.assertEqual(self.calls[-1][0], "气温十点二度")
            with self.assertRaises(easy_tts.CapabilityError):
                adapter.synthesize("Hello", "zf_001")
