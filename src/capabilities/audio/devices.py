import threading
import time

import numpy as np

from .._support import DeviceLock


class AudioDevices:
    """The only backend that opens the host microphone and speaker."""

    def __init__(self, config):
        self.config = config
        self.lock = DeviceLock("audio:host-audio")
        self.input = None

    def reserve(self):
        self.lock.acquire()

    def open(self, callback):
        import sounddevice as sd

        self.reserve()
        try:
            self.input = sd.InputStream(
                device=self.config.input_device,
                samplerate=self.config.sample_rate,
                channels=self.config.channels,
                dtype="float32",
                callback=lambda data, frames, timing, status: callback(
                    data, str(status) if status else ""
                ),
            )
            self.input.start()
        except Exception:
            self.close()
            raise

    def play(self, audio, sample_rate, speed, interrupted):
        import sounddevice as sd

        audio = np.asarray(audio, dtype=np.float32)
        channels = 1 if audio.ndim == 1 else audio.shape[1]
        rate = int(sample_rate * speed)
        index = 0
        first_buffer = None
        finished = threading.Event()

        def callback(outdata, frames, timing, status):
            nonlocal index, first_buffer
            if status:
                raise sd.CallbackAbort
            outdata.fill(0)
            if interrupted():
                raise sd.CallbackStop
            part = audio[index:index + frames]
            if part.ndim == 1:
                part = part[:, None]
            outdata[:len(part)] = part
            if index == 0 and len(part):
                first_buffer = time.monotonic()
            index += len(part)
            if index >= len(audio):
                raise sd.CallbackStop

        with sd.OutputStream(
            device=self.config.output_device,
            samplerate=rate,
            channels=channels,
            dtype="float32",
            callback=callback,
            finished_callback=finished.set,
        ) as stream:
            while not finished.wait(.02):
                if interrupted():
                    stream.abort()
                    break
            if not interrupted() and index < len(audio):
                raise OSError("Audio output terminated before all samples were played")
        return first_buffer

    def close(self):
        if self.input:
            self.input.stop()
            self.input.close()
            self.input = None
        self.lock.release()
