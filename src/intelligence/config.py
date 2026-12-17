"""Validated, immutable behavior settings. No ROS, CLI or hardware dependencies."""
from dataclasses import fields, is_dataclass, replace
import json
import math
from typing import get_args, get_origin


def decode_options(payload):
    if not payload:
        return {}
    if len(payload.encode("utf-8")) > 65536:
        raise ValueError("Behavior configuration exceeds 64 KiB")
    values = json.loads(payload)
    if not isinstance(values, dict):
        raise ValueError("Expected a JSON object")
    return values


def overlay(base, values, prefix=""):
    """Replace only specified fields, recursively. Lists replace rather than append."""
    if not isinstance(values, dict):
        raise ValueError(f"Expected a mapping at {prefix or 'root'}")
    schema = {f.name: f.type for f in fields(base)}
    updates = {}
    for key, value in values.items():
        path = f"{prefix}{key}"
        if key not in schema:
            raise ValueError(f"Unknown setting: {path}")
        current, kind = getattr(base, key), schema[key]
        if is_dataclass(current):
            value = overlay(current, value, path + ".")
        elif kind is float or kind == (float | None):
            if value is None and kind != float:
                updates[key] = None
                continue
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError(f"{path} requires a finite number")
            value = float(value)
        elif get_origin(kind) is tuple and get_args(kind) == (str, ...):
            if not isinstance(value, (list, tuple)) or not all(isinstance(x, str) for x in value):
                raise ValueError(f"{path} requires a list of strings")
            value = tuple(value)
        elif type(value) is not kind:
            raise ValueError(f"Invalid type for {path}")
        updates[key] = value
    return replace(base, **updates)
