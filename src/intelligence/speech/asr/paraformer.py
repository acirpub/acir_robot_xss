"""Reuses the existing offline contextual Paraformer/FSMN inference settings."""
from pathlib import Path
try:
    from ....capabilities._support import config_values, relative_path
except ImportError:
    from capabilities._support import config_values, relative_path
from .engine import ASREngine, parse_hotwords


class Paraformer:
    def __init__(self, config):
        base, data = config_values(config)
        self.engine = ASREngine(base, str(relative_path(base, data["model"])),
                                str(relative_path(base, data["vad_model"])), data.get("device", "auto"))
        self.hotwords = relative_path(base, data["hotwords"])
        self.words = parse_hotwords(self.hotwords.read_text(encoding="utf-8-sig"))

    def recognize(self, audio):
        return self.engine.recognize(audio, self.words)

    def close(self):
        self.engine = None
