"""Synchronous commissioning prompts: finish speaking BEFORE hardware action."""
from pathlib import Path
import threading
import time
import wave
import numpy as np


class AnnouncementError(RuntimeError):
    pass


class SpeechPrompter:
    def __init__(self, root, *, config=None, audio_config=None, engine_factory=None,
                 audio_factory=None, normalizer=None):
        self.root = Path(root)
        if config is None:
            from acir_robot_xss.intelligence import SpeechConfig
            from acir_robot_xss.capabilities._support import config_path
            config = SpeechConfig.from_yaml(config_path("speech"))
        if audio_config is None:
            from acir_robot_xss.capabilities import AudioConfig
            from acir_robot_xss.capabilities._support import config_path
            audio_config = AudioConfig.from_yaml(config_path("audio"))
        self.config = config
        self.audio_config = audio_config
        self._engine_factory, self._audio_factory = engine_factory, audio_factory
        self._normalizer = normalizer
        self._engine = None
        self._lock = threading.RLock()
        self._closed = False

    def say(self, text, *, wav_path=None):
        normalize = self._normalizer
        if normalize is None:
            from acir_robot_xss.intelligence.speech.text_normalizer import normalize
        with self._lock:
            if self._closed:
                raise AnnouncementError('Speech prompter is closed')
            player = None
            try:
                if self._audio_factory is None:
                    from acir_robot_xss.capabilities.audio.devices import AudioDevices
                    audio_factory = AudioDevices
                else:
                    audio_factory = self._audio_factory
                player = audio_factory(self.audio_config)
                player.reserve()
                if self._engine is None:
                    if self._engine_factory is None:
                        from acir_robot_xss.intelligence.speech.tts.easy_tts import EasyTTS
                        self._engine = EasyTTS(
                            self.config.tts_config,
                            voice=self.config.voice,
                            voices=self.config.voices,
                        )
                    else:
                        # Keep injected test/vendor factories backward compatible
                        # with the original single-config argument contract.
                        self._engine = self._engine_factory(self.config.tts_config)
                deadline = time.monotonic()+self.config.max_speak_seconds
                print('语音提示：'+text, flush=True)
                audio, rate = self._engine.synthesize(normalize(text), self.config.voice)
                audio = np.asarray(audio, dtype=np.float32)
                if audio.ndim != 1 or not audio.size or not np.isfinite(audio).all() or rate <= 0:
                    raise ValueError('Announcement produced invalid mono audio')
                if time.monotonic() >= deadline:
                    raise TimeoutError('Announcement synthesis timed out')
                if wav_path is not None:
                    with wave.open(str(wav_path),'wb') as f:
                        f.setnchannels(1); f.setsampwidth(2); f.setframerate(rate)
                        f.writeframes((np.clip(audio,-1,1)*32767).astype(np.int16).tobytes())
                player.play(audio, rate, 1, lambda:time.monotonic()>=deadline)
                if time.monotonic() >= deadline:
                    raise TimeoutError('Announcement playback timed out')
                return dict(voice=self.config.voice, seconds=len(audio)/rate,
                            peak=float(np.max(np.abs(audio))), sample_rate=rate,
                            device=getattr(getattr(self._engine,'engine',None),'device','unknown'),
                            wav=str(wav_path) if wav_path else None)
            except Exception as exc:
                raise AnnouncementError(f'语音提示失败，未开始后续测试动作：{exc}') from exc
            finally:
                # Release audio before another Audio capability opens the device.
                if player is not None:
                    player.close()

    def close(self):
        with self._lock:
            if self._engine is not None:
                self._engine.close(); self._engine = None
            self._closed = True
