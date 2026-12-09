"""YuNet face detection accelerated by ONNX Runtime.

The detector intentionally loads only the small face detector.  Identity
recognition and landmark models are separate concerns and are not needed by
face-follow behavior.
"""

from __future__ import annotations

import logging
import math
from pathlib import Path

import numpy as np


log = logging.getLogger(__name__)


DEFAULT_MODEL = Path(__file__).resolve().parent / "models" / "face_detection_yunet_2023mar.onnx"


class YuNetONNXDetector:
    """Run the OpenCV Zoo YuNet model with an explicit ONNX provider policy."""

    _STRIDES = (8, 16, 32)

    def __init__(
        self,
        *,
        model_file=None,
        providers=("CUDAExecutionProvider", "CPUExecutionProvider"),
        require_gpu=True,
        score_threshold=.7,
        nms_threshold=.3,
        top_k=5000,
        session_factory=None,
    ):
        model_file = Path(model_file or DEFAULT_MODEL).expanduser().resolve()
        if not model_file.is_file():
            raise FileNotFoundError(f"YuNet ONNX model not found: {model_file}")
        if not 0 < score_threshold <= 1 or not 0 < nms_threshold <= 1:
            raise ValueError("YuNet score and NMS thresholds must be in (0, 1]")
        if top_k < 1:
            raise ValueError("YuNet top_k must be positive")

        try:
            import onnxruntime as ort
        except ImportError as exc:
            raise RuntimeError(
                "YuNet ONNX backend requires onnxruntime-gpu"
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
        # CUDA/cuDNN are installed as Python packages in the self-contained
        # Conda environment.  Ask ORT to load those libraries explicitly so
        # deployment does not depend on a machine-wide LD_LIBRARY_PATH.
        if "CUDAExecutionProvider" in selected and hasattr(ort, "preload_dlls"):
            ort.preload_dlls()
        factory = session_factory or ort.InferenceSession
        self._session = factory(str(model_file), providers=list(selected))
        active = tuple(self._session.get_providers())
        if require_gpu and (not active or active[0] != "CUDAExecutionProvider"):
            raise RuntimeError(
                "YuNet GPU was required but CUDA is not the active provider; active: "
                + ", ".join(active)
            )

        model_input = self._session.get_inputs()[0]
        shape = model_input.shape
        if len(shape) != 4 or not isinstance(shape[2], int) or not isinstance(shape[3], int):
            raise ValueError(f"Unsupported YuNet input shape: {shape!r}")
        self._input_name = model_input.name
        self._input_height = shape[2]
        self._input_width = shape[3]
        if self._input_height % 32 or self._input_width % 32:
            raise ValueError("YuNet input dimensions must be multiples of 32")
        self.score_threshold = float(score_threshold)
        self.nms_threshold = float(nms_threshold)
        self.top_k = int(top_k)
        self.model_file = model_file
        self.providers = active
        log.info(
            "YuNet ONNX detector ready: provider=%s model=%s input=%dx%d",
            active[0], model_file, self._input_width, self._input_height,
        )

    def _prepare(self, image):
        import cv2

        height, width = image.shape[:2]
        scale = min(self._input_width / width, self._input_height / height)
        resized_width = max(1, round(width * scale))
        resized_height = max(1, round(height * scale))
        pad_x = (self._input_width - resized_width) // 2
        pad_y = (self._input_height - resized_height) // 2
        resized = cv2.resize(image, (resized_width, resized_height), interpolation=cv2.INTER_LINEAR)
        canvas = np.zeros((self._input_height, self._input_width, 3), dtype=np.uint8)
        canvas[pad_y:pad_y + resized_height, pad_x:pad_x + resized_width] = resized
        # YuNet expects unnormalised BGR float32 in NCHW order.
        tensor = np.ascontiguousarray(canvas.transpose(2, 0, 1)[None], dtype=np.float32)
        return tensor, scale, pad_x, pad_y, width, height

    def detect(self, image):
        import cv2

        tensor, scale, pad_x, pad_y, image_width, image_height = self._prepare(image)
        outputs = self._session.run(None, {self._input_name: tensor})
        candidates = []
        for index, stride in enumerate(self._STRIDES):
            cls = np.clip(outputs[index][0, :, 0], 0, 1)
            obj = np.clip(outputs[index + 3][0, :, 0], 0, 1)
            scores = np.sqrt(cls * obj)
            indices = np.flatnonzero(scores >= self.score_threshold)
            if indices.size == 0:
                continue
            grid_width = self._input_width // stride
            boxes = outputs[index + 6][0]
            for anchor in indices:
                row, column = divmod(int(anchor), grid_width)
                offset_x, offset_y, log_width, log_height = boxes[anchor]
                center_x = (column + float(offset_x)) * stride
                center_y = (row + float(offset_y)) * stride
                box_width = math.exp(float(log_width)) * stride
                box_height = math.exp(float(log_height)) * stride
                x = (center_x - box_width / 2 - pad_x) / scale
                y = (center_y - box_height / 2 - pad_y) / scale
                x2 = min(float(image_width), (center_x + box_width / 2 - pad_x) / scale)
                y2 = min(float(image_height), (center_y + box_height / 2 - pad_y) / scale)
                x = max(0.0, x)
                y = max(0.0, y)
                if x2 > x and y2 > y:
                    candidates.append((x, y, x2 - x, y2 - y, float(scores[anchor])))

        if not candidates:
            return ()
        candidates.sort(key=lambda item: item[4], reverse=True)
        candidates = candidates[:self.top_k]
        kept = cv2.dnn.NMSBoxes(
            [item[:4] for item in candidates],
            [item[4] for item in candidates],
            self.score_threshold,
            self.nms_threshold,
            top_k=self.top_k,
        )
        if len(kept) == 0:
            return ()
        return tuple(candidates[int(index)] for index in np.asarray(kept).reshape(-1))

