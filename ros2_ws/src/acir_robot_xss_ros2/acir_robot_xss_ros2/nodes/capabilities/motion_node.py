import time

from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.node import Node
from sensor_msgs.msg import JointState
from std_msgs.msg import Bool

from acir_robot_xss.capabilities import Code, Gestures, JointTarget, Motion
from acir_robot_xss_interfaces.action import Gesture, MoveJoints
from acir_robot_xss_interfaces.msg import JointCommand
from acir_robot_xss_interfaces.srv import GetCapabilities, StopJoints

from ...adapters import joint_statuses_to_ros_state
from ...common import json_text, run_node
from .head_stream_gate import HeadStreamGate


class MotionNode(Node):
    def __init__(self, config):
        super().__init__("motion_node", namespace=config.namespace)
        self._motion = Motion(); self._motion.start(); self._gestures = Gestures(self._motion)
        self._initialize_homes(config)
        self._group = ReentrantCallbackGroup()
        self._gate = HeadStreamGate()
        self._blocked_pub = self.create_publisher(Bool, "motion/head/stream_blocked", 1)
        self._joint_pub = self.create_publisher(JointState, "motion/joint_states", 10)
        self.create_subscription(JointCommand, "motion/head/cmd_pos",
                                 lambda msg: self._position_command(msg, "head_"), 10,
                                 callback_group=self._group)
        self.create_subscription(JointCommand, "motion/head/cmd_stream",
                                 lambda msg: self._position_command(
                                     msg, "head_", streaming=True
                                 ), 1, callback_group=self._group)
        self.create_subscription(JointCommand, "motion/arm/cmd_pos",
                                 lambda msg: self._position_command(msg, ("left_arm_", "right_arm_")), 10,
                                 callback_group=self._group)
        self.create_service(StopJoints, "motion/stop", self._stop, callback_group=self._group)
        self.create_service(GetCapabilities, "motion/get_capabilities", self._capabilities,
                            callback_group=self._group)
        self._move_action = ActionServer(self, MoveJoints, "motion/move_joints",
            execute_callback=self._execute_move, goal_callback=self._move_goal,
            cancel_callback=lambda _: CancelResponse.ACCEPT, callback_group=self._group)
        self._gesture_action = ActionServer(self, Gesture, "motion/gesture",
            execute_callback=self._execute_gesture, goal_callback=self._gesture_goal,
            cancel_callback=lambda _: CancelResponse.REJECT, callback_group=self._group)
        self.create_timer(1.0 / config.joint_state_hz, self._publish_joints,
                          callback_group=self._group)

    def _initialize_homes(self, config):
        if not config.motion_home_enabled:
            self.get_logger().info("Startup joint homing is disabled by configuration")
            return
        self.get_logger().info("Initializing all configured joints to logical home")
        result = self._gestures.zero_all(continue_on_error=True)
        data = result.data or {}
        succeeded = ", ".join(data.get("succeeded", ())) or "none"
        if result.code == Code.OK:
            self.get_logger().info(f"Startup joint homing completed: {succeeded}")
            return
        message = f"Startup joint homing completed with warnings: {result.message}"
        if config.motion_home_failure_policy == "fail":
            raise RuntimeError(message)
        self.get_logger().warning(message)

    def _targets(self, names, positions, velocities):
        if not names or len(names) != len(positions) or len(names) != len(velocities):
            raise ValueError("names, positions and velocities must have equal nonzero lengths")
        if len(set(names)) != len(names):
            raise ValueError("joint names must be unique")
        return [JointTarget(name, position, velocity) for name, position, velocity in
                zip(names, positions, velocities)]

    def _position_command(self, message, prefixes, *, streaming=False):
        prefixes = (prefixes,) if isinstance(prefixes, str) else prefixes
        try:
            if any(not name.startswith(prefixes) for name in message.names):
                raise ValueError("command contains a joint outside this interface")
            targets = self._targets(
                message.names, message.positions, message.velocities
            )
            if streaming:
                self._gate.stream(self._motion.set_stream_positions, targets)
            else:
                with self._gate.manual("head_" in prefixes):
                    self._motion.set_positions(targets)
        except Exception as exc:
            self.get_logger().error(
                f"Position command rejected: {exc}", throttle_duration_sec=5.0
            )

    def _joint_state(self):
        return joint_statuses_to_ros_state(
            self._motion.get_status(), JointState, self.get_clock().now().to_msg()
        )

    def _publish_joints(self):
        self._blocked_pub.publish(Bool(data=self._gate.blocked))
        self._joint_pub.publish(self._joint_state())

    def _move_goal(self, request):
        try:
            self._targets(request.names, request.positions, request.velocities)
            return GoalResponse.ACCEPT
        except Exception:
            return GoalResponse.REJECT

    def _execute_move(self, goal):
        with self._gate.manual(any(n.startswith("head_") for n in goal.request.names)):
            return self._run_move(goal)

    def _run_move(self, goal):
        output = MoveJoints.Result()
        try:
            timeout = goal.request.timeout or 10.0
            task = self._motion.move(self._targets(goal.request.names, goal.request.positions,
                                                   goal.request.velocities), timeout)
            while not task.done:
                if goal.is_cancel_requested:
                    task.cancel()
                goal.publish_feedback(MoveJoints.Feedback(current=self._joint_state()))
                time.sleep(.05)
            result = task.wait(); output.success = result.code == Code.OK; output.message = result.message
            if result.code == Code.CANCELLED: goal.canceled()
            elif output.success: goal.succeed()
            else: goal.abort()
        except Exception as exc:
            output.message = str(exc); goal.abort()
        return output

    def _gesture_goal(self, request):
        return GoalResponse.ACCEPT if request.name in self._gestures.available else GoalResponse.REJECT

    def _execute_gesture(self, goal):
        name = goal.request.name
        uses_head = name in ("reset", "surprise") or any(
            j.startswith("head_") for j in Gestures.REQUIREMENTS.get(name, ()))
        with self._gate.manual(uses_head):
            return self._run_gesture(goal)

    def _run_gesture(self, goal):
        output = Gesture.Result()
        if goal.is_cancel_requested:
            goal.canceled(); output.message = "Cancelled before execution"; return output
        try:
            goal.publish_feedback(Gesture.Feedback(state="RUNNING"))
            angle = goal.request.angle_deg or None
            result = self._gestures.run(goal.request.name, angle, bypass_cooldown=True)
            output.success = result.code == Code.OK; output.message = result.message
            goal.succeed() if output.success else goal.abort()
        except Exception as exc:
            output.message = str(exc); goal.abort()
        return output

    def _stop(self, request, response):
        try:
            with self._gate.manual(not request.joints or any(
                    n.startswith("head_") for n in request.joints)):
                result = self._motion.stop(request.joints)
            response.success = result.code == Code.OK; response.message = result.message
        except Exception as exc:
            response.message = str(exc)
        return response

    def _capabilities(self, _, response):
        response.success = True
        response.json = json_text({"joints": self._motion.get_capabilities(),
                                   "gestures": sorted(self._gestures.available)})
        return response

    def destroy_node(self):
        self._move_action.destroy(); self._gesture_action.destroy(); self._motion.close()
        return super().destroy_node()


def main(args=None):
    run_node(MotionNode, args)
