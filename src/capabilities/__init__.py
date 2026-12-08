"""Native capabilities. Importing this package never opens hardware or loads models."""
from .audio import Audio, AudioConfig
from .camera import Camera, CameraConfig
from .input import Input, InputConfig
from .motion import GestureConfig, Gestures, Motion, MotionConfig, JointConfig, JointTarget
from .screen import Screen, ScreenConfig
from .speech import Speech, SpeechConfig
from .manager import CapabilityManager
from .types import AudioFrame, CapabilityError, Code, InputEvent, Result

__all__ = ["Audio", "AudioConfig", "AudioFrame", "Camera", "CameraConfig", "Input", "InputConfig", "InputEvent",
           "GestureConfig", "Gestures", "Motion", "MotionConfig", "JointConfig",
           "JointTarget", "Screen", "ScreenConfig", "Speech", "SpeechConfig",
           "CapabilityManager", "CapabilityError", "Code", "Result"]
