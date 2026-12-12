from dataclasses import asdict, dataclass, is_dataclass
from enum import Enum
import json
import math
import os
from pathlib import Path

import yaml


@dataclass(frozen=True)
class RosConfig:
    robot_id: str
    namespace: str
    domain_id: int
    rmw_implementation: str
    nodes: dict
    status_hz: float
    joint_state_hz: float
    vision_hz: float
    motion_home_enabled: bool
    motion_home_failure_policy: str


def ros_config_path():
    override = os.environ.get("ACIR_ROBOT_XSS_ROS2_CONFIG", "").strip()
    if override:
        path = Path(override).expanduser().resolve()
    else:
        from acir_robot_xss.capabilities._support import config_path
        path = config_path("ros2")
    if not path.is_file():
        raise FileNotFoundError(path)
    return path


def load_ros_config(path=None):
    path = Path(path).resolve() if path else ros_config_path()
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    data = raw.get("ros2", {})
    robot_id = str(data.get("robot_id", "")).strip()
    namespace = str(data.get("namespace", "")).strip()
    domain_id = data.get("domain_id")
    rmw = str(data.get("rmw_implementation", "")).strip()
    rates = data.get("rates", {})
    nodes = data.get("nodes", {})
    startup = data.get("startup", {})
    if not robot_id or not robot_id.replace("_", "").replace("-", "").isalnum():
        raise ValueError("ros2.robot_id must be a stable alphanumeric identifier")
    if not namespace.startswith("/") or namespace == "/" or "//" in namespace:
        raise ValueError("ros2.namespace must be an absolute non-root ROS namespace")
    if type(domain_id) is not int or not 0 <= domain_id <= 232:
        raise ValueError("ros2.domain_id must be an integer from 0 to 232")
    if not rmw.startswith("rmw_"):
        raise ValueError("ros2.rmw_implementation must name an RMW implementation")
    values = [float(rates.get(name, default)) for name, default in
              (("status_hz", 2), ("joint_state_hz", 10), ("vision_hz", 30))]
    if not all(math.isfinite(value) and value > 0 for value in values):
        raise ValueError("ROS publish rates must be positive finite values")
    motion_home_enabled = startup.get("motion_home_enabled", True)
    motion_home_failure_policy = str(
        startup.get("motion_home_failure_policy", "warn")
    ).strip().lower()
    if type(motion_home_enabled) is not bool:
        raise ValueError("ros2.startup.motion_home_enabled must be boolean")
    if motion_home_failure_policy not in {"warn", "fail"}:
        raise ValueError(
            "ros2.startup.motion_home_failure_policy must be 'warn' or 'fail'"
        )
    return RosConfig(
        robot_id, namespace.rstrip("/"), domain_id, rmw, dict(nodes), *values,
        motion_home_enabled, motion_home_failure_policy,
    )


def prepare_environment(config):
    # Explicit process environment remains a supported deployment override.
    os.environ.setdefault("ROS_DOMAIN_ID", str(config.domain_id))
    os.environ.setdefault("RMW_IMPLEMENTATION", config.rmw_implementation)


def json_text(value):
    def default(item):
        # JointCapability and similar contracts are dataclasses with a `name`
        # field. Preserve their complete metadata instead of collapsing them to
        # that field. Enum members are the objects that should serialize by name.
        if is_dataclass(item):
            return asdict(item)
        if isinstance(item, Enum):
            return item.name
        if hasattr(item, "__dict__"):
            return item.__dict__
        return str(item)
    return json.dumps(value, ensure_ascii=False, allow_nan=False, default=default)


def stamp_from_float(value):
    from builtin_interfaces.msg import Time
    seconds = max(0.0, float(value))
    sec = int(seconds)
    return Time(sec=sec, nanosec=int((seconds - sec) * 1_000_000_000))


def run_node(factory, args=None):
    config = load_ros_config()
    prepare_environment(config)
    import rclpy
    from rclpy.executors import MultiThreadedExecutor
    rclpy.init(args=args)
    node = factory(config)
    executor = MultiThreadedExecutor(num_threads=4)
    executor.add_node(node)
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        executor.shutdown()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
