from pathlib import Path
import os
import shlex
import subprocess

import yaml
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction, SetEnvironmentVariable
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def _node_python():
    # Direct ros2 launch uses system Python and may not have the SDK on sys.path.
    root = os.environ.get("ACIR_ROBOT_XSS_HOME")
    if not root:
        workspace = next((p for p in Path(__file__).resolve().parents if p.name == "ros2_ws"), None)
        root = workspace.parent if workspace else Path.home() / "acir_robot_xss"
    resolver = Path(root) / "src/runtime/conda_env.py"
    return subprocess.check_output(
        ["/usr/bin/python3", "-I", str(resolver), "--python"], text=True
    ).rstrip("\n")


def _launch(context):
    path = Path(LaunchConfiguration("config_file").perform(context)).expanduser().resolve()
    selected_node = LaunchConfiguration("node_name").perform(context).strip()
    data = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("ros2", {})
    namespace = str(data.get("namespace", "")).strip()
    domain_id = data.get("domain_id")
    rmw = str(data.get("rmw_implementation", "")).strip()
    nodes = data.get("nodes", {})
    if not namespace.startswith("/") or type(domain_id) is not int or not rmw:
        raise ValueError(f"Invalid ROS 2 configuration: {path}")
    actions = [
        SetEnvironmentVariable("ACIR_ROBOT_XSS_ROS2_CONFIG", str(path)),
        SetEnvironmentVariable("ROS_DOMAIN_ID", str(domain_id)),
        SetEnvironmentVariable("RMW_IMPLEMENTATION", rmw),
    ]
    if not data.get("enabled", True):
        return actions
    python_executable = _node_python()
    known_nodes = ("speech", "vision", "display", "motion", "input", "robot_state", "intelligence")
    if selected_node and selected_node != "all" and selected_node not in known_nodes:
        raise ValueError(f"Unknown ROS 2 node_name: {selected_node}")
    selected_nodes = known_nodes if selected_node in ("", "all") else (selected_node,)
    for name in selected_nodes:
        if nodes.get(name, True):
            actions.append(Node(package="acir_robot_xss_ros2", executable=f"{name}_node",
                                name=f"{name}_node",
                                prefix=shlex.quote(python_executable),
                                output="screen", emulate_tty=True))
    return actions


def generate_launch_description():
    root = Path(os.environ.get("ACIR_ROBOT_XSS_CONFIG_DIR", Path.home() / "acir_robot_xss" / "configs"))
    default = root / "ros2" / "config.yaml"
    return LaunchDescription([
        DeclareLaunchArgument("config_file", default_value=str(default),
                              description="Central ROS 2 adapter configuration"),
        DeclareLaunchArgument("node_name", default_value="all",
                              description="Node to start, or 'all' for every enabled node"),
        OpaqueFunction(function=_launch),
    ])
