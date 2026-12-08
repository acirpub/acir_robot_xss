import os
import threading
import time
import uuid

from ..capabilities._support import config_path, config_values
from .errors import CliError


class Ros2Runtime:
    """A private rclpy context used by one short-lived CLI process."""

    def __init__(self, connect_timeout=3.0, command_timeout=120.0):
        self.connect_timeout = float(connect_timeout)
        self.command_timeout = float(command_timeout)
        self._goals = []
        self._goals_lock = threading.Lock()
        self._closed = False

        path = config_path("ros2")
        _, document = config_values(path)
        raw = document.get("ros2", {})
        if not isinstance(raw, dict):
            raise CliError("INVALID_ARGUMENT", f"Invalid ROS 2 configuration: {path}")
        self.namespace = str(raw.get("namespace", "")).strip().rstrip("/")
        if not self.namespace.startswith("/"):
            raise CliError("INVALID_ARGUMENT", "ros2.namespace must be absolute")
        self.robot_id = str(raw.get("robot_id", "")).strip()
        self.nodes = raw.get("nodes", {}) if isinstance(raw.get("nodes", {}), dict) else {}
        os.environ["ROS_DOMAIN_ID"] = str(int(raw.get("domain_id", 0)))
        rmw = str(raw.get("rmw_implementation", "")).strip()
        if rmw:
            os.environ["RMW_IMPLEMENTATION"] = rmw

        try:
            import rclpy
            from rclpy.context import Context
            from rclpy.executors import MultiThreadedExecutor
        except (ImportError, OSError) as exc:
            raise CliError(
                "SERVICE_UNAVAILABLE",
                "ROS 2 Python environment is unavailable. Source /opt/ros/jazzy/setup.bash "
                "and ros2_ws/install/setup.bash before using xiaosuansuan.",
            ) from exc

        self.rclpy = rclpy
        self.context = Context()
        try:
            rclpy.init(context=self.context)
            name = f"xiaosuansuan_cli_{os.getpid()}_{uuid.uuid4().hex[:6]}"
            self.node = rclpy.create_node(name, context=self.context,
                                          use_global_arguments=False)
            self.executor = MultiThreadedExecutor(num_threads=2, context=self.context)
            self.executor.add_node(self.node)
            self.thread = threading.Thread(target=self.executor.spin, daemon=True,
                                           name="xiaosuansuan-ros2")
            self.thread.start()
        except Exception as exc:
            try:
                self.context.shutdown()
            except Exception:
                pass
            raise CliError("SERVICE_UNAVAILABLE", f"Unable to initialize ROS 2: {exc}") from exc

    def name(self, relative):
        return f"{self.namespace}/{str(relative).lstrip('/')}"

    def wait_for_publisher(self, relative, timeout=None):
        timeout = self.connect_timeout if timeout is None else float(timeout)
        name = self.name(relative)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.node.count_publishers(name) > 0:
                return name
            time.sleep(.05)
        raise CliError(
            "SERVICE_UNAVAILABLE",
            f"ROS 2 publisher unavailable: {name}. Start the XiaoSuansuan ROS 2 nodes first.",
        )

    @staticmethod
    def _wait_future(future, timeout, description):
        deadline = time.monotonic() + timeout
        while not future.done() and time.monotonic() < deadline:
            time.sleep(.01)
        if not future.done():
            raise CliError("TIMEOUT", f"Timed out waiting for {description}")
        exception = future.exception()
        if exception is not None:
            raise CliError("EXECUTION_FAILED", f"{description} failed: {exception}")
        return future.result()

    def call(self, service_type, relative, request, timeout=None):
        timeout = self.connect_timeout if timeout is None else float(timeout)
        name = self.name(relative)
        client = self.node.create_client(service_type, name)
        try:
            if not client.wait_for_service(timeout_sec=self.connect_timeout):
                raise CliError(
                    "SERVICE_UNAVAILABLE",
                    f"ROS 2 service unavailable: {name}. Start the XiaoSuansuan ROS 2 nodes first.",
                )
            return self._wait_future(client.call_async(request), timeout, name)
        finally:
            self.node.destroy_client(client)

    def action(self, action_type, relative, goal, timeout=None):
        from rclpy.action import ActionClient

        timeout = self.command_timeout if timeout is None else float(timeout)
        name = self.name(relative)
        client = ActionClient(self.node, action_type, name)
        goal_handle = None
        try:
            if not client.wait_for_server(timeout_sec=self.connect_timeout):
                raise CliError(
                    "SERVICE_UNAVAILABLE",
                    f"ROS 2 action unavailable: {name}. Start the XiaoSuansuan ROS 2 nodes first.",
                )
            goal_handle = self._wait_future(
                client.send_goal_async(goal), self.connect_timeout, f"{name} goal acceptance"
            )
            if not goal_handle.accepted:
                raise CliError("EXECUTION_FAILED", f"ROS 2 action goal rejected: {name}")
            with self._goals_lock:
                self._goals.append(goal_handle)
            wrapped = self._wait_future(goal_handle.get_result_async(), timeout, name)
            return wrapped.result
        except KeyboardInterrupt:
            if goal_handle is not None:
                try:
                    self._wait_future(goal_handle.cancel_goal_async(), 2.0, f"cancel {name}")
                except Exception:
                    pass
            raise
        finally:
            with self._goals_lock:
                if goal_handle in self._goals:
                    self._goals.remove(goal_handle)
            client.destroy()

    def cancel_active_actions(self):
        """Request cancellation for actions owned by this persistent client."""
        with self._goals_lock:
            goals = tuple(self._goals)
        for goal in goals:
            try:
                goal.cancel_goal_async()
            except Exception:
                pass
        return len(goals)

    def one_message(self, message_type, relative, timeout=None, qos=10):
        timeout = self.connect_timeout if timeout is None else float(timeout)
        self.wait_for_publisher(relative, min(timeout, self.connect_timeout))
        event = threading.Event()
        received = []

        def callback(message):
            if not received:
                received.append(message)
                event.set()

        subscription = self.node.create_subscription(message_type, self.name(relative), callback, qos)
        try:
            if not event.wait(timeout):
                raise CliError("TIMEOUT", f"No ROS 2 message received: {self.name(relative)}")
            return received[0]
        finally:
            self.node.destroy_subscription(subscription)

    def messages(self, message_type, relative, callback, once=False, timeout=None, qos=10):
        self.wait_for_publisher(relative)
        done = threading.Event()

        def deliver(message):
            accepted = callback(message)
            if once and accepted is not False:
                done.set()

        subscription = self.node.create_subscription(message_type, self.name(relative), deliver, qos)
        try:
            done.wait(timeout)
        finally:
            self.node.destroy_subscription(subscription)

    def close(self):
        if self._closed:
            return
        self._closed = True
        self.cancel_active_actions()
        try:
            self.executor.remove_node(self.node)
            self.executor.shutdown(timeout_sec=1.0)
            self.node.destroy_node()
        finally:
            if self.context.ok():
                self.context.shutdown()
            if threading.current_thread() is not self.thread:
                self.thread.join(timeout=1.0)
