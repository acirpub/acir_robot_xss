from dataclasses import dataclass
from pathlib import Path

try:
    from .....capabilities._support import config_path, config_values
except ImportError:
    from capabilities._support import config_path, config_values
from ....config import overlay


@dataclass(frozen=True)
class FaceRecognitionConfig:
    enabled: bool = True
    backend: str = "insightface"
    model_file: str = "~/.insightface/models/buffalo_s/w600k_mbf.onnx"
    providers: tuple[str, ...] = ("CUDAExecutionProvider", "CPUExecutionProvider")
    persons_dir: str = "~/acir_robot_xss/data/persons"
    similarity_threshold: float = .50
    min_margin: float = .08
    confirm_hits: int = 3
    max_recognition_hz: float = 8.
    min_face_width: int = 80
    cache_embeddings: bool = True

    def __post_init__(self):
        if self.backend != "insightface" or not self.providers:
            raise ValueError("Expected insightface backend and ONNX providers")
        if not self.model_file.strip() or not self.persons_dir.strip():
            raise ValueError("Model and persons directory are required")
        if not (0 < self.similarity_threshold <= 1 and 0 <= self.min_margin <= 1):
            raise ValueError("Invalid identity matching thresholds")
        if not (1 <= self.confirm_hits <= 30 and .5 <= self.max_recognition_hz <= 30
                and self.min_face_width > 0):
            raise ValueError("Invalid recognition timing or face width")

    @classmethod
    def from_yaml(cls, path=None):
        base, data = config_values(path or config_path(
            "intelligence/perception/vision", "face_recognition.yaml"))
        for key in ("model_file", "persons_dir"):
            if key in data and isinstance(data[key], str) and data[key].strip():
                data[key] = str(base / Path(data[key]).expanduser())
        return overlay(cls(), data)
