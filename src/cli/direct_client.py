from dataclasses import replace
import math
from pathlib import Path
import threading
import time

from ..capabilities._support import config_path, config_values
from ..capabilities.vision import Vision, VisionConfig
from ..capabilities.input import Input, InputConfig
from ..capabilities.motion import Gestures, JointTarget, Motion, MotionConfig
from ..capabilities.audio import Audio, AudioConfig
from ..capabilities.display import Display, DisplayConfig
from ..intelligence.speech import Speech, SpeechConfig
from ..capabilities.types import CapabilityError, Code
from .client import RobotClient


class DirectClient(RobotClient):
    """Open only the hardware needed by one CLI command, then close it."""

    def __init__(self):
        self._resources = []

    def _open(self, capability):
        capability.start()
        self._resources.append(capability)
        return capability

    def close(self):
        error = None
        for resource in reversed(self._resources):
            try:
                resource.close()
            except Exception as exc:
                error = error or exc
        self._resources.clear()
        if error:
            raise error

    def capabilities(self):
        motion = MotionConfig.from_yaml(config_path("motion"))
        audio = AudioConfig.from_yaml(config_path("audio"))
        speech = SpeechConfig.from_yaml(config_path("speech"))
        _, catalog = config_values(DisplayConfig.from_yaml(config_path("display")).catalog)
        vision = VisionConfig.from_yaml(config_path("vision"))
        input_config = InputConfig.from_yaml(config_path("input"))
        return {
            "motion": {j.name: {"min_deg": round(math.degrees(j.min_position), 3),
                                  "max_deg": round(math.degrees(j.max_position), 3),
                                  "max_speed_deg_s": round(math.degrees(j.max_velocity), 3)}
                       for j in motion.joints},
            "audio": {"capture": audio.capture_enabled, "sample_rate": audio.sample_rate,
                      "channels": audio.channels},
            "speech": {"voices": list(speech.voices), "asr": "paraformer",
                       "tts": "easy_tts_server"},
            "display": {"expressions": list(catalog.get("expressions", {}))},
            "vision": {"device": vision.device, "width": vision.width,
                       "height": vision.height, "fps": vision.fps},
            "input": {"backend": input_config.backend, "inputs": sorted(set(input_config.controls.values()))},
        }

    def status(self, module):
        factories = {
            "audio": lambda: Audio(AudioConfig.from_yaml(config_path("audio"))),
            "vision": lambda: Vision(VisionConfig.from_yaml(config_path("vision"))),
            "display": lambda: Display(DisplayConfig.from_yaml(config_path("display"))),
            "motion": lambda: Motion(MotionConfig.from_yaml(config_path("motion"))),
            "input": lambda: Input(InputConfig.from_yaml(config_path("input"))),
        }
        if module not in factories and module != "speech":
            raise CapabilityError(Code.INVALID_ARGUMENT, f"Unknown capability: {module}")
        if module == "speech":
            audio = self._open(Audio(AudioConfig.from_yaml(config_path("audio"))))
            capability = self._open(Speech(audio, SpeechConfig.from_yaml(config_path("speech"))))
        else:
            capability = self._open(factories[module]())
        if module == "vision":
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and capability.get_status()["width"] == 0:
                time.sleep(.05)
        return capability.get_status()

    def say(self, text, voice="", speed=1, timeout=120):
        audio_config = replace(AudioConfig.from_yaml(config_path("audio")), capture_enabled=False)
        audio = self._open(Audio(audio_config))
        config = replace(SpeechConfig.from_yaml(config_path("speech")), enable_asr=False)
        module = self._open(Speech(audio, config))
        result = module.speak(text, voice, speed).wait(timeout)
        if result.code != Code.OK:
            raise CapabilityError(result.code, result.message)
        return result

    def listen(self, once=False, timeout=None, callback=print):
        audio = self._open(Audio(AudioConfig.from_yaml(config_path("audio"))))
        module = self._open(Speech(audio, SpeechConfig.from_yaml(config_path("speech"))))
        done = threading.Event()
        def deliver(result):
            callback(result.text)
            if once:
                done.set()
        subscription = module.subscribe_asr(deliver)
        try:
            done.wait(timeout)
        finally:
            subscription.close()

    def vision_frame(self, timeout=5):
        module = self._open(Vision(VisionConfig.from_yaml(config_path("vision"))))
        deadline = time.monotonic() + timeout
        while True:
            try:
                return module.get_latest_frame()
            except CapabilityError as exc:
                if exc.code != Code.NOT_READY or time.monotonic() >= deadline:
                    raise
                time.sleep(.05)

    def vision_frames(self, timeout=5):
        module = self._open(Vision(VisionConfig.from_yaml(config_path("vision"))))
        deadline = time.monotonic() + timeout
        sequence = -1
        while True:
            try:
                frame = module.get_latest_frame()
                if frame.sequence != sequence:
                    sequence = frame.sequence
                    yield frame
                time.sleep(.01)
            except CapabilityError as exc:
                if exc.code != Code.NOT_READY or time.monotonic() >= deadline:
                    raise
                time.sleep(.05)

    def set_expression(self, expression, duration=5):
        module = self._open(Display(DisplayConfig.from_yaml(config_path("display"))))
        result = module.set_expression(expression)
        if duration > 0:
            time.sleep(duration)
        return result

    def set_text(self, region, text, duration=5, alignment="center"):
        module = self._open(Display(DisplayConfig.from_yaml(config_path("display"))))
        result = module.set_text(region, text, duration, alignment)
        if duration > 0:
            time.sleep(duration)
        return result

    def gesture(self, name, angle=None, bypass_cooldown=False):
        motion = self._open(Motion(MotionConfig.from_yaml(config_path("motion"))))
        return Gestures(motion).run(name, angle, bypass_cooldown=bypass_cooldown)

    def move_joint(self, name, position_deg, speed_deg_s):
        motion = self._open(Motion(MotionConfig.from_yaml(config_path("motion"))))
        result = motion.set_positions([JointTarget(name, math.radians(position_deg), math.radians(speed_deg_s))])
        return result

    def move_relative(self, name, delta_deg, speed_deg_s):
        motion = self._open(Motion(MotionConfig.from_yaml(config_path("motion"))))
        deadline = time.monotonic() + 2
        status = next(item for item in motion.get_status() if item.name == name)
        while not status.position_valid and time.monotonic() < deadline:
            time.sleep(.05)
            status = next(item for item in motion.get_status() if item.name == name)
        if not status.position_valid:
            raise CapabilityError(Code.NOT_READY, f"No fresh feedback: {name}")
        target = math.degrees(status.position) + delta_deg
        result = motion.set_positions([JointTarget(name, math.radians(target), math.radians(speed_deg_s))])
        return result, target

    def joint_status(self):
        motion = self._open(Motion(MotionConfig.from_yaml(config_path("motion"))))
        deadline = time.monotonic() + 2
        status = motion.get_status()
        while time.monotonic() < deadline and not all(item.position_valid for item in status):
            time.sleep(.05); status = motion.get_status()
        return status

    def input_events(self, key=None, once=False, timeout=None, callback=print):
        module = self._open(Input(InputConfig.from_yaml(config_path("input"))))
        done = threading.Event()
        def deliver(event):
            if key and event.input_id != key and event.key_code != key:
                return
            callback(event)
            if once:
                done.set()
        subscription = module.subscribe_events(deliver)
        try:
            done.wait(timeout)
        finally:
            subscription.close()
