"""Five-point similarity alignment and the buffalo_s ArcFace embedding model."""
from hashlib import sha256
from pathlib import Path

import numpy as np

from ..face_detection import BuffaloSDetector


# ArcFace 112x112 canonical eye, nose and mouth coordinates.
REFERENCE = np.array([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366],
                      [41.5493, 92.3655], [70.7299, 92.2041]], dtype=np.float64)


def aligned(image, landmarks):
    import cv2
    points = np.asarray(landmarks, dtype=np.float64).reshape(5, 2)
    if not np.isfinite(points).all() or np.linalg.norm(points[0] - points[1]) < 4:
        raise ValueError("Invalid eye landmarks")
    # Least-squares rotation, uniform scale and translation, without reflections.
    centered = points - points.mean(axis=0)
    x, y = centered.T
    u, v = (REFERENCE - REFERENCE.mean(axis=0)).T
    scale = np.sum(centered ** 2)
    a, b = (x @ u + y @ v) / scale, (x @ v - y @ u) / scale
    transform = np.array([[a, -b], [b, a]])
    offset = REFERENCE.mean(axis=0) - transform @ points.mean(axis=0)
    if np.mean((points @ transform.T + offset - REFERENCE) ** 2) > 64:
        raise ValueError("Face landmarks cannot be aligned reliably")
    return cv2.warpAffine(image, np.column_stack((transform, offset)), (112, 112))


def unit(vector):
    v = np.asarray(vector, dtype=np.float32).reshape(-1)
    length = np.linalg.norm(v)
    if not np.isfinite(length) or length < 1e-8:
        raise ValueError("Invalid face embedding")
    return v / length


class Encoder:
    def __init__(self, config, detection, *, cpu=False):
        self.config = config
        self.detection = detection
        self._detector = self._session = None
        self._cpu = cpu
        model = Path(config.model_file).expanduser()
        with model.open("rb") as stream:
            digest = sha256(b"arcface-112-v1")
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        digest.update(str(config.min_face_width).encode())
        self.fingerprint = digest.hexdigest()

    def encode(self, image, landmarks):
        import cv2
        face = aligned(image, landmarks)
        if self._session is None:
            import onnxruntime as ort
            providers = ["CPUExecutionProvider"] if self._cpu else [
                p for p in self.config.providers if p in ort.get_available_providers()]
            if not providers:
                raise RuntimeError("No face recognition ONNX provider available")
            options = ort.SessionOptions()
            options.intra_op_num_threads = 1
            self._session = ort.InferenceSession(str(Path(self.config.model_file).expanduser()),
                                                 sess_options=options, providers=providers)
        blob = cv2.dnn.blobFromImage(face, 1. / 127.5, (112, 112), (127.5,) * 3, swapRB=True)
        feature = self._session.run(None, {self._session.get_inputs()[0].name: blob})[0]
        return unit(feature)

    def photo(self, data):
        import cv2
        image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError("无法解码登记照片")
        if self._detector is None:
            self._detector = BuffaloSDetector(model_file=self.detection.buffalo_model_file,
                                              providers=("CPUExecutionProvider",), require_gpu=False)
        faces = self._detector.detect_with_landmarks(image)
        if len(faces) != 1:
            raise ValueError(f"每张登记照片须有且只有一张人脸，当前检测到 {len(faces)} 张")
        face = faces[0]
        if face[2] < self.config.min_face_width:
            raise ValueError("照片中的人脸过小，请换用更清晰的近照")
        return self.encode(image, face[5])
