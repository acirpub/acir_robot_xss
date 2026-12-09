"""Face detector interface and bundled OpenCV implementation."""

from .api import FaceDetector
from .buffalo_s import BuffaloSDetector
from .opencv_haar import OpenCVHaarDetector
from .yunet_onnx import YuNetONNXDetector

__all__ = [
    "BuffaloSDetector", "FaceDetector", "OpenCVHaarDetector",
    "YuNetONNXDetector",
]

