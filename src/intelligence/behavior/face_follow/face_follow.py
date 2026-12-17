"""Run face following as a ROS 2 client of vision_node and motion_node."""

import argparse
import logging
from pathlib import Path
import signal
import sys
import threading


ROOT = Path(__file__).resolve().parents[4]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

try:
    from .behavior import FaceFollow, FaceFollowConfig
    from .ros2_adapters import RosFacePerceptionSource, RosMotionClient, follow_lock, stream_health
    from ....runtime import EventBus
except ImportError:
    from intelligence.behavior import FaceFollow, FaceFollowConfig
    from runtime import EventBus
    from ros2_adapters import RosFacePerceptionSource, RosMotionClient, follow_lock, stream_health


def parser():
    result = argparse.ArgumentParser(description="小算算 ROS 2 面部跟随示例")
    result.add_argument("--behavior-config", type=Path)
    result.add_argument("--ros-config", type=Path)
    result.add_argument("--connect-timeout", type=float, default=5.0)
    result.add_argument("--verbose", action="store_true")
    return result


def main(argv=None):
    args = parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    # Import ROS lazily so --help and source-tree tests do not require a
    # sourced ROS environment.
    try:
        from acir_robot_xss_ros2.common import load_ros_config, prepare_environment
        config = load_ros_config(args.ros_config)
        prepare_environment(config)
        import rclpy
        from rclpy.executors import SingleThreadedExecutor
        from rclpy.node import Node
        from rclpy.qos import qos_profile_sensor_data
        from rclpy.signals import SignalHandlerOptions
        from sensor_msgs.msg import JointState
        from acir_robot_xss_interfaces.msg import FaceObservation, JointCommand
        from acir_robot_xss_interfaces.srv import GetCapabilities
        from acir_robot_xss_ros2.adapters import ros_to_face_observation
    except (ImportError, OSError) as exc:
        raise SystemExit(
            "ROS 2 Python modules are unavailable. Activate the project environment "
            "and source /opt/ros/jazzy/setup.bash plus ros2_ws/install/setup.bash."
        ) from exc

    if not config.nodes.get("vision", True) or not config.nodes.get("motion", True):
        raise SystemExit("ROS 2 vision and motion nodes must both be enabled")

    stop = threading.Event()
    for name in ("SIGINT", "SIGTERM"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: stop.set())

    # Keep SIGINT/SIGTERM under this application's stop event. Otherwise
    # rclpy may invalidate the context while the executor is still spinning.
    rclpy.init(args=None, signal_handler_options=SignalHandlerOptions.NO)
    node = Node("face_follow_client", namespace=config.namespace)
    # All subscriptions and the one startup service response are lightweight.
    # A multi-threaded executor needlessly keeps several Python worker threads
    # active and consumes substantial CPU on the robot even while idle.
    executor = SingleThreadedExecutor()
    executor.add_node(node)
    spin_thread = threading.Thread(
        target=executor.spin, daemon=True, name="face-follow-ros2"
    )
    spin_thread.start()

    perception = RosFacePerceptionSource(
        node,
        FaceObservation,
        qos_profile_sensor_data,
        ros_to_face_observation,
    )
    motion = RosMotionClient(node, JointState, JointCommand, GetCapabilities)
    event_bus = EventBus()
    follow = FaceFollow(
        perception,
        motion,
        FaceFollowConfig.from_yaml(args.behavior_config),
        event_bus=event_bus,
        stream_health=lambda now: stream_health(perception, motion, now),
    )
    owner = follow_lock(node)
    status_subscription = follow.subscribe_status(
        lambda status: logging.info("face-follow state: %s", status)
    )
    try:
        owner.acquire()
        perception.start()
        motion.start(args.connect_timeout)
        perception.wait_for_observation(args.connect_timeout)
        follow.start()
        logging.info(
            "ROS 2 face following started from perception/face_target in %s; "
            "press Ctrl+C to stop",
            config.namespace,
        )
        while not stop.wait(1):
            logging.debug(
                "perception=%s follow=%s",
                perception.get_status(), follow.get_status(),
            )
    finally:
        status_subscription.close()
        # Stop in-process behavior first, then stop the ROS executor before
        # destroying ROS subscriptions/publishers. Destroying entities while a
        # callback is active produces rclpy "Destroyable" cleanup warnings.
        for resource in (follow,):
            try:
                resource.close()
            except Exception:
                logging.exception("Failed to close %s", type(resource).__name__)
        owner.release()
        executor.shutdown(timeout_sec=2.0)
        spin_thread.join(timeout=2.0)
        for resource in (motion, perception):
            try:
                resource.close()
            except Exception:
                logging.exception("Failed to close %s", type(resource).__name__)
        event_bus.close()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
