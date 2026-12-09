"""Rendering backends owned by the Display capability."""

from .mpv import MpvPlayer
from .opencv import OpenCVDisplay, monitor_rectangle

__all__ = ["MpvPlayer", "OpenCVDisplay", "monitor_rectangle"]
