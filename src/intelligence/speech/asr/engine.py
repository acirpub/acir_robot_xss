"""Headless, offline-only version of asr_worker ASREngine and hotword helpers."""
from pathlib import Path
from threading import Lock
import json
import logging

MODEL_ID = "iic/speech_paraformer-large-contextual_asr_nat-zh-cn-16k-common-vocab8404"
VAD_MODEL_ID = "iic/speech_fsmn_vad_zh-cn-16k-common-pytorch"


class _FunASRNoiseFilter(logging.Filter):
    PREFIXES = (
        "Attempting to parse hotwords as str",
        "Attempting to parse hotwords from local txt",
        "Initialized hotword list from file",
        "Hotword list:",
        "decoding, utt:",
    )

    def filter(self, record):
        return not record.getMessage().startswith(self.PREFIXES)


_FUNASR_NOISE_FILTER = _FunASRNoiseFilter()


def install_funasr_log_filter():
    root = logging.getLogger()
    if not any(isinstance(item, _FunASRNoiseFilter) for item in root.filters):
        root.addFilter(_FUNASR_NOISE_FILTER)


def parse_hotwords(text):
    return list(dict.fromkeys(
        line.strip() for line in text.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ))


def result_text(result):
    if result is None:
        return ""
    if isinstance(result, dict):
        return str(result.get("text") or "").strip()
    if isinstance(result, list):
        return "".join(result_text(item) for item in result).strip()
    raise TypeError(f"Unexpected ASR result type: {type(result).__name__}")


def local_model(root, model_id, required):
    path = Path(model_id).expanduser()
    if not path.is_absolute():
        path = Path(root).expanduser() / path
    path = path.resolve()
    missing = [name for name in required if not (path / name).is_file()]
    if missing:
        raise FileNotFoundError(f"ASR local model incomplete: {path}; missing: {', '.join(missing)}. Automatic download is disabled.")
    return str(path)


class ASREngine:
    """Same Paraformer/FSMN-VAD inference method as the supplied asr_worker."""

    def __init__(self, root, model_id=MODEL_ID, vad_id=VAD_MODEL_ID,
                 device="cuda", model_factory=None):
        model_path = local_model(root, model_id, (
            "config.yaml", "configuration.json", "model.pt", "tokens.json", "seg_dict", "am.mvn",
        ))
        vad_path = local_model(root, vad_id, (
            "config.yaml", "configuration.json", "model.pt", "am.mvn",
        ))
        # Validate JSON before importing FunASR; missing/corrupt files never fall
        # back to a remote repository ID.
        for path in (model_path, vad_path):
            json.loads((Path(path) / "configuration.json").read_text(encoding="utf-8"))
        if device == "auto":
            import torch
            device = "cuda:0" if torch.cuda.is_available() else "cpu"
        if model_factory is None:
            from funasr import AutoModel
            model_factory = AutoModel
        self.device = device
        install_funasr_log_filter()
        self.model = model_factory(
            model=model_path, vad_model=vad_path,
            vad_kwargs={"max_single_segment_time": 30000},
            device=device, hub="ms", disable_update=True, disable_pbar=True,
        )
        self._lock = Lock()

    def recognize(self, audio, hotwords):
        kwargs = dict(input=audio, batch_size_s=60, batch_size_threshold_s=30,
                      disable_pbar=True)
        if hotwords:
            kwargs["hotword"] = " ".join(hotwords)
        with self._lock:
            return result_text(self.model.generate(**kwargs))
