"""Local face identification for the selected visual target."""
from .config import FaceRecognitionConfig
from .model import Encoder
from .persons import PersonStore
from .worker import FaceRecognizer

__all__ = ["FaceRecognitionConfig", "Encoder", "PersonStore", "FaceRecognizer"]
