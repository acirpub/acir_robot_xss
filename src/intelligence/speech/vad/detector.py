from pathlib import Path
try:
    from ....capabilities._support import config_values, relative_path
except ImportError:
    from capabilities._support import config_values, relative_path


class Silero:
    def __init__(self, config):
        base, data = config_values(config)
        path = relative_path(base, data["model"])
        if not path.is_file():
            raise FileNotFoundError(f"Local Silero weights missing: {path}; downloads disabled")
        import torch
        self.torch = torch
        # File objects avoid libtorch fopen failures for Chinese Windows paths.
        with path.open("rb") as stream:
            self.model = torch.jit.load(stream, map_location="cpu").eval()
        self.threshold = float(data.get("threshold", .3))
        if not 0 <= self.threshold <= 1:
            raise ValueError("Invalid VAD threshold")

    def speech(self, audio, sample_rate):
        from silero_vad import get_speech_timestamps
        with self.torch.no_grad():
            spans = get_speech_timestamps(self.torch.from_numpy(audio.copy()), self.model,
                                         sampling_rate=sample_rate, threshold=self.threshold,
                                         return_seconds=False)
        self.spans = tuple((int(s["start"]), int(s["end"])) for s in spans)
        return bool(spans)

    def reset(self):
        self.model.reset_states()

    def close(self):
        self.model = None
