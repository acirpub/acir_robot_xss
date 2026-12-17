"""SCRFD face detector from the InsightFace ``buffalo_s`` model pack.

The detector loads only ``det_500m.onnx`` through the ONNX Runtime already used
by the project.  It deliberately avoids importing the full InsightFace Python
package, whose unrelated rendering and augmentation dependencies are not
needed for face-follow.
"""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np


log = logging.getLogger(__name__)
DEFAULT_MODEL = Path("~/.insightface/models/buffalo_s/det_500m.onnx")


class BuffaloSDetector:
    """Return face boxes using buffalo_s's SCRFD ``det_500m`` model."""

    _STRIDES = (8, 16, 32)

    def __init__(
        self,
        *,
        model_file=None,
        providers=("CUDAExecutionProvider", "CPUExecutionProvider"),
        require_gpu=True,
        score_threshold=.5,
        nms_threshold=.4,
        input_width=640,
        input_height=640,
        top_k=5000,
        session_factory=None,
    ):
        model_file = Path(model_file or DEFAULT_MODEL).expanduser().resolve()
        if not model_file.is_file():
            raise FileNotFoundError(f"buffalo_s detector model not found: {model_file}")
        if not 0 < score_threshold <= 1 or not 0 < nms_threshold <= 1:
            raise ValueError("buffalo_s score and NMS thresholds must be in (0, 1]")
        if input_width <= 0 or input_height <= 0:
            raise ValueError("buffalo_s input dimensions must be positive")
        if input_width % 32 or input_height % 32:
            raise ValueError("buffalo_s input dimensions must be multiples of 32")
        if top_k < 1:
            raise ValueError("buffalo_s top_k must be positive")

        try:
            import onnxruntime as ort
        except ImportError as exc:
            raise RuntimeError(
                "buffalo_s ONNX backend requires onnxruntime-gpu"
            ) from exc
        requested = tuple(str(item) for item in providers)
        available = tuple(ort.get_available_providers())
        if require_gpu and "CUDAExecutionProvider" not in available:
            raise RuntimeError(
                "CUDAExecutionProvider is unavailable; installed providers: "
                + ", ".join(available)
            )
        selected = tuple(item for item in requested if item in available)
        if not selected:
            raise RuntimeError(
                "None of the requested ONNX providers are available: "
                + ", ".join(requested)
            )
        if "CUDAExecutionProvider" in selected and hasattr(ort, "preload_dlls"):
            ort.preload_dlls()

        factory = session_factory or ort.InferenceSession
        self._session = factory(str(model_file), providers=list(selected))
        active = tuple(self._session.get_providers())
        if require_gpu and (not active or active[0] != "CUDAExecutionProvider"):
            raise RuntimeError(
                "buffalo_s GPU was required but CUDA is not the active provider; active: "
                + ", ".join(active)
            )
        self._input_name = self._session.get_inputs()[0].name
        self.input_width = int(input_width)
        self.input_height = int(input_height)
        self.score_threshold = float(score_threshold)
        self.nms_threshold = float(nms_threshold)
        self.top_k = int(top_k)
        self.model_file = model_file
        self.providers = active
        log.info(
            "buffalo_s SCRFD detector ready: provider=%s model=%s input=%dx%d",
            active[0], model_file, self.input_width, self.input_height,
        )

    def _prepare(self, image):
        import cv2

        height, width = image.shape[:2]
        scale = min(self.input_width / width, self.input_height / height)
        resized_width = max(1, round(width * scale))
        resized_height = max(1, round(height * scale))
        resized = cv2.resize(
            image, (resized_width, resized_height), interpolation=cv2.INTER_LINEAR
        )
        canvas = np.zeros((self.input_height, self.input_width, 3), dtype=np.uint8)
        canvas[:resized_height, :resized_width] = resized
        tensor = cv2.dnn.blobFromImage(
            canvas, 1.0 / 128.0, (self.input_width, self.input_height),
            (127.5, 127.5, 127.5), swapRB=True,
        )
        return tensor, scale, width, height

    @staticmethod
    def _anchors(width, height, stride, count):
        centers = np.stack(np.mgrid[:height, :width][::-1], axis=-1)
        centers = (centers * stride).astype(np.float32).reshape(-1, 2)
        if count > 1:
            centers = np.repeat(centers, count, axis=0)
        return centers

    @staticmethod
    def _decode(points, distances):
        return np.column_stack((
            points[:, 0] - distances[:, 0],
            points[:, 1] - distances[:, 1],
            points[:, 0] + distances[:, 2],
            points[:, 1] + distances[:, 3],
        ))

    def _nms(self, candidates):
        if not candidates:
            return ()
        boxes = np.asarray([item[:4] for item in candidates], dtype=np.float32)
        scores = np.asarray([item[4] for item in candidates], dtype=np.float32)
        x1, y1 = boxes[:, 0], boxes[:, 1]
        x2, y2 = x1 + boxes[:, 2], y1 + boxes[:, 3]
        areas = np.maximum(0, x2 - x1) * np.maximum(0, y2 - y1)
        order = scores.argsort()[::-1]
        kept = []
        while order.size:
            index = int(order[0])
            kept.append(index)
            if order.size == 1:
                break
            rest = order[1:]
            xx1 = np.maximum(x1[index], x1[rest])
            yy1 = np.maximum(y1[index], y1[rest])
            xx2 = np.minimum(x2[index], x2[rest])
            yy2 = np.minimum(y2[index], y2[rest])
            overlap = np.maximum(0, xx2 - xx1) * np.maximum(0, yy2 - yy1)
            union = areas[index] + areas[rest] - overlap
            iou = np.divide(overlap, union, out=np.zeros_like(overlap), where=union > 0)
            order = rest[iou <= self.nms_threshold]
        return tuple(candidates[index] for index in kept)

    def detect(self, image):
        return tuple(row[:5] for row in self.detect_with_landmarks(image))

    def detect_with_landmarks(self, image):
        tensor, scale, image_width, image_height = self._prepare(image)
        outputs = self._session.run(None, {self._input_name: tensor})
        if len(outputs) < len(self._STRIDES) * 2:
            raise RuntimeError(f"Unexpected buffalo_s output count: {len(outputs)}")
        candidates = []
        level_count = len(self._STRIDES)
        for level, stride in enumerate(self._STRIDES):
            scores = np.asarray(outputs[level]).reshape(-1)
            distances = np.asarray(outputs[level + level_count]).reshape(-1, 4)
            grid_width = self.input_width // stride
            grid_height = self.input_height // stride
            cell_count = grid_width * grid_height
            if cell_count <= 0 or scores.size % cell_count:
                raise RuntimeError(
                    f"Unexpected buffalo_s score shape at stride {stride}: "
                    f"{np.asarray(outputs[level]).shape}"
                )
            anchor_count = scores.size // cell_count
            points = self._anchors(grid_width, grid_height, stride, anchor_count)
            if distances.shape[0] != points.shape[0]:
                raise RuntimeError(
                    f"buffalo_s box count mismatch at stride {stride}"
                )
            indices = np.flatnonzero(scores >= self.score_threshold)
            if indices.size == 0:
                continue
            boxes = self._decode(points[indices], distances[indices] * stride)
            landmarks = [()] * len(indices)
            if len(outputs) >= 3 * level_count:
                offsets = np.asarray(outputs[level + 2 * level_count])
                if offsets.size == points.shape[0] * 10:
                    delta = offsets.reshape(-1, 5, 2)[indices] * stride
                    landmarks = (points[indices, None, :] + delta) / scale
            for box, score, marks in zip(boxes, scores[indices], landmarks):
                x1 = max(0.0, float(box[0]) / scale)
                y1 = max(0.0, float(box[1]) / scale)
                x2 = min(float(image_width), float(box[2]) / scale)
                y2 = min(float(image_height), float(box[3]) / scale)
                if x2 > x1 and y2 > y1:
                    candidates.append((x1, y1, x2 - x1, y2 - y1, float(score),
                                       tuple(map(tuple, marks))))
        candidates.sort(key=lambda item: item[4], reverse=True)
        return self._nms(candidates[:self.top_k])
