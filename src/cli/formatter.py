from dataclasses import asdict, is_dataclass
from enum import Enum
import json
import math
from pathlib import Path


def primitive(value):
    if is_dataclass(value):
        return primitive(asdict(value))
    if isinstance(value, Enum):
        return value.name
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(k): primitive(v) for k, v in value.items()}
    if isinstance(value, (tuple, list, set)):
        return [primitive(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def emit(result, json_mode=False):
    payload = primitive(result)
    if json_mode:
        print(json.dumps(payload, ensure_ascii=False, allow_nan=False))
        return
    if payload.get("message"):
        print(payload["message"])
    if payload.get("data") is not None:
        print(json.dumps(payload["data"], ensure_ascii=False, indent=2, allow_nan=False))
