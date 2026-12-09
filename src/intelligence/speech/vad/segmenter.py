"""Each input sample enters the utterance at most once (no prebuffer/window overlap)."""
import numpy as np


class Segmenter:
    def __init__(self, sample_rate, pre_seconds, silence_seconds, min_seconds, max_seconds):
        self.pre_size = int(pre_seconds * sample_rate)
        self.silence_size = int(silence_seconds * sample_rate)
        self.min_size = int(min_seconds * sample_rate)
        self.max_size = int(max_seconds * sample_rate)
        self.reset()

    def reset(self):
        self.pre = np.empty(0, dtype=np.float32)
        self.parts = []
        self.total = self.silent = self.voiced = 0

    def feed(self, chunk, speech):
        chunk = np.asarray(chunk, dtype=np.float32).reshape(-1)
        if not self.parts:
            if not speech:
                self.pre = np.concatenate((self.pre, chunk))[-self.pre_size:] if self.pre_size else self.pre[:0]
                return None
            # pre contains only PRIOR samples; current chunk is appended once.
            self.parts = [self.pre.copy()]
            self.total = self.pre.size
        self.parts.append(chunk.copy())
        self.total += chunk.size
        self.voiced += chunk.size if speech else 0
        self.silent = 0 if speech else self.silent + chunk.size
        if self.silent >= self.silence_size or self.total >= self.max_size:
            result = np.concatenate(self.parts) if self.voiced >= self.min_size else None
            self.reset()
            return result
        return None
