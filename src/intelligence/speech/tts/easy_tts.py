"""Adapter for the exact backend used by the existing robot.

The old code used create_tts_engine() with opaque package-managed weights.
Do not pretend an unverified model_root is honored by that third-party package.
"""
import inspect
import logging
import os
import re
import threading
import numpy as np

try:
    from ....capabilities._support import config_values, relative_path
    from ....capabilities.types import CapabilityError, Code
except ImportError:
    from capabilities._support import config_values, relative_path
    from capabilities.types import CapabilityError, Code

from ..text_normalizer import abbreviation_pattern, kokoro_chunks, normalize
from .english import EnglishPhonemes

log = logging.getLogger(__name__)
_factory_lock = threading.Lock()


def _configured_voices(data):
    values = data.get("voices", [data.get("voice", "zf_001")])
    if not isinstance(values, list) or not values:
        raise ValueError("voices must be a nonempty YAML list")
    voices = tuple(values)
    if any(not isinstance(item, str) or re.fullmatch(r"z[fm]_\d{3}", item) is None for item in voices):
        raise ValueError("Chinese voice identifiers must look like zf_001 or zm_010")
    if len(set(voices)) != len(voices):
        raise ValueError("voices must not contain duplicates")
    default = data.get("voice", voices[0])
    if default not in voices:
        raise ValueError("The default voice must be included in voices")
    return voices, default


class EasyTTS:
    def __init__(self, config, *, voice=None, voices=None):
        base, data = config_values(config)
        data = dict(data)
        if voices is not None:
            data["voices"] = list(voices)
        if voice is not None:
            data["voice"] = voice
        root = relative_path(base, data["model_root"])
        self.voices, self.voice = _configured_voices(data)
        if not data.get("verified_local_models"):
            raise CapabilityError(Code.NOT_READY, "TTS weights/factory configuration have not been verified. See tts/models/zh/README.md")
        if not root.is_dir() or not any(root.rglob("*.pt")) and not any(root.rglob("*.onnx")) and not any(root.rglob("*.safetensors")):
            raise FileNotFoundError(f"No verified local TTS weights in {root}")
        self.languages = ("zh",)
        self.language = "zh"
        self.terms = {}
        self.pattern = None
        self.local = data.get("local_chinese", False)
        if self.local:
            english = data.get("english", {})
            if not isinstance(english, dict) or type(english.get("enabled", True)) is not bool:
                raise ValueError("english.enabled must be a boolean")
            accent = english.get("accent", "us")
            language = data.get("language", "auto")
            if language not in ("auto", "zh", "en") or accent not in ("us", "gb"):
                raise ValueError("Expected language auto/zh/en and english.accent us/gb")
            en_callable = None
            if english.get("enabled", True):
                if data.get("pronunciation_file"):
                    _, dictionary = config_values(relative_path(base, data["pronunciation_file"]))
                    self.terms = dictionary.get("abbreviations", {})
                    self.pattern = abbreviation_pattern(self.terms)
                try:
                    en_callable = EnglishPhonemes(accent)
                except (ImportError, OSError, RuntimeError) as exc:
                    log.warning("English phonemizer unavailable, Chinese TTS remains enabled: %s", exc)
                else:
                    self.languages = ("zh", "en")
                    self.language = language
            self.engine = _local_chinese(root, data, en_callable)
            self.sample_rate = self.engine.sample_rate
            return
        from easy_tts_server import create_tts_engine
        kwargs = data.get("factory_kwargs", {})
        if not isinstance(kwargs, dict):
            raise ValueError("factory_kwargs must be a mapping")
        # Explicit ${MODEL_ROOT} expansion; only real supported factory parameters.
        kwargs = {k: v.replace("${MODEL_ROOT}", str(root)) if isinstance(v, str) else v for k, v in kwargs.items()}
        inspect.signature(create_tts_engine).bind(**kwargs)
        with _factory_lock:
            keys = ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "MODELSCOPE_OFFLINE")
            previous = {k: os.environ.get(k) for k in keys}
            try:
                for key in keys:
                    os.environ[key] = "1"
                self.engine = create_tts_engine(**kwargs)
            finally:
                for key, value in previous.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value
        self.sample_rate = next((int(getattr(self.engine, key)) for key in ("sample_rate", "sampling_rate", "sr")
                                 if isinstance(getattr(self.engine, key, None), int) and getattr(self.engine, key) > 0),
                                int(data.get("sample_rate", 24000)))

    def synthesize(self, text, voice):
        text = normalize(text, language=self.language, terms=self.terms, pattern=self.pattern)
        if self.local and "en" not in self.languages and re.search("[a-zA-Z]", text):
            if not re.search(r"[\u3400-\u9fff]", text):
                raise CapabilityError(Code.UNSUPPORTED, "English TTS is disabled or unavailable")
            log.warning("English TTS unavailable, mixed speech will omit English words")
        # "zh" selects the local voice bank. English is handled inside its G2P.
        audio = np.asarray(self.engine.tts(text, language="zh", voice=voice), dtype=np.float32)
        if audio.ndim not in (1, 2) or not audio.size or not np.isfinite(audio).all():
            raise ValueError("TTS returned invalid audio")
        return audio, self.sample_rate

    def close(self):
        self.engine = None


def _local_chinese(root, data, en_callable):
    """Verified robot120 easy_tts_server 0.1.0 / Kokoro 0.9.4 Chinese core.

    Reuse its audio cleanup, model, Chinese frontend and 1.1 synthesis speed;
    avoid its factory's implicit HF downloads, English models and silent errors.
    """
    import json
    import torch
    from kokoro import KModel, KPipeline
    from easy_tts_server.tts.synthesis_core import SynthesisCore
    voices, default_voice = _configured_voices(data)
    required = ("config.json", "kokoro-v1_1-zh.pth")
    for name in required:
        if not (root / name).is_file():
            raise FileNotFoundError(f"Missing local Chinese TTS asset: {root / name}")
    for voice in voices:
        path = root / "voices" / f"{voice}.pt"
        if not path.is_file():
            raise FileNotFoundError(f"Missing local Chinese voice: {path}")

    class LocalChinese(SynthesisCore):
        def __init__(self):
            self.repo_id = "hexgrad/Kokoro-82M-v1.1-zh"
            requested = data.get("device", "auto")
            self.device = ("cuda" if torch.cuda.is_available() else "cpu") if requested == "auto" else requested
            self.sample_rate = 24000
            self.speed = 1.1
            self.voices = {"zh": list(voices)}
            self.default_voices = {"zh": default_voice}
            config = json.loads((root / "config.json").read_text(encoding="utf-8"))
            self.model = KModel(repo_id=self.repo_id, config=config, model=str(root / "kokoro-v1_1-zh.pth")).to(self.device).eval()
            pipeline = KPipeline(lang_code="z", repo_id=self.repo_id, model=self.model,
                                 en_callable=en_callable)
            for voice in voices:
                with (root / "voices" / f"{voice}.pt").open("rb") as stream:
                    pipeline.voices[voice] = torch.load(stream, weights_only=True, map_location="cpu")
            self.pipelines = {"zh": pipeline}

        def tts(self, text, language="zh", voice=default_voice):
            if language != "zh" or voice not in self.voices["zh"]:
                raise ValueError("Unknown local Kokoro voice bank or voice")
            # Unlike the old next(generator), consume every chunk of the phrase.
            chunks = [
                self._clean_audio(item.audio)
                for chunk in kokoro_chunks(text)
                for item in self.pipelines["zh"](chunk, voice=voice, speed=self.speed)
            ]
            if not chunks:
                raise RuntimeError("TTS generated no audio")
            audio = np.concatenate(chunks).astype(np.float32, copy=False)
            if not audio.size or not np.isfinite(audio).all() or np.max(np.abs(audio)) < 1e-6:
                raise RuntimeError("TTS returned empty/silent/invalid audio")
            return audio
    return LocalChinese()
