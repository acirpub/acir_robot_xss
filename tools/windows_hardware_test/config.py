from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sys

import yaml


@dataclass(frozen=True)
class Joint:
    name: str
    label: str
    servo_id: int
    direction: int
    min_deg: float
    max_deg: float
    stop_mode: str


@dataclass(frozen=True)
class AppConfig:
    profile: str
    camera_index: int
    camera_width: int
    camera_height: int
    camera_fps: int
    camera_fourcc: str
    audio_rate: int
    audio_channels: int
    audio_seconds: float
    baudrate: int
    test_angle_deg: float
    test_velocity_deg_s: float
    joints: tuple[Joint, ...]
    expected_key: str


def application_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def config_dir() -> Path:
    external = application_dir() / "configs"
    if external.is_dir():
        return external
    return Path(__file__).resolve().parent / "configs"


def available_profiles() -> list[str]:
    return sorted(path.stem for path in config_dir().glob("*.yaml"))


def load_config(profile: str) -> AppConfig:
    path = config_dir() / f"{profile}.yaml"
    if not path.is_file():
        raise FileNotFoundError(f"找不到机器人配置：{path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    camera = data.get("camera", {})
    audio = data.get("audio", {})
    servo = data.get("servo", {})
    input_config = data.get("input", {})
    joints = tuple(
        Joint(
            name=str(item["name"]),
            label=str(item.get("label", item["name"])),
            servo_id=int(item["servo_id"]),
            direction=int(item.get("direction", 1)),
            min_deg=float(item["min_deg"]),
            max_deg=float(item["max_deg"]),
            stop_mode=str(item.get("stop_mode", "release")),
        )
        for item in servo.get("joints", [])
    )
    if not joints:
        raise ValueError(f"{path} 未配置舵机")
    if any(j.direction not in {-1, 1} or j.stop_mode not in {"hold", "release"} for j in joints):
        raise ValueError("舵机 direction/stop_mode 配置无效")
    return AppConfig(
        profile=str(data.get("profile", profile)),
        camera_index=int(camera.get("preferred_index", 0)),
        camera_width=int(camera.get("width", 640)),
        camera_height=int(camera.get("height", 480)),
        camera_fps=int(camera.get("fps", 30)),
        camera_fourcc=str(camera.get("fourcc", "MJPG")),
        audio_rate=int(audio.get("sample_rate", 16000)),
        audio_channels=int(audio.get("channels", 1)),
        audio_seconds=float(audio.get("record_seconds", 5)),
        baudrate=int(servo.get("baudrate", 115200)),
        test_angle_deg=float(servo.get("test_angle_deg", 5)),
        test_velocity_deg_s=float(servo.get("test_velocity_deg_s", 30)),
        joints=joints,
        expected_key=str(input_config.get("expected_key", "enter")).lower(),
    )

