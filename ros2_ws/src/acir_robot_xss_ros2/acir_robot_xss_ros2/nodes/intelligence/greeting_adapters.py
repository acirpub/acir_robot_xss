"""ROS outputs for auto_greet. Runs on its subscriber thread, never spins the node."""
import threading
import time
import uuid

from rclpy.action import ActionClient
from acir_robot_xss_interfaces.action import Gesture, Speak
from acir_robot_xss_interfaces.srv import SetExpression


def _wait(future, cancel, timeout):
    deadline = time.monotonic() + timeout
    while not future.done():
        if time.monotonic() >= deadline:
            raise TimeoutError("Greeting output timed out")
        if cancel.wait(.03):
            raise InterruptedError("Greeting cancelled")
    return future.result()


def _send(client, request, cancel, feedback=None):
    if cancel.is_set() or not client.server_is_ready():
        raise RuntimeError("Action unavailable or cancelled")
    future = client.send_goal_async(request, feedback_callback=feedback)
    try:
        goal = _wait(future, cancel, 1.)
    except (InterruptedError, TimeoutError):
        def cancel_late(reply):
            if not reply.exception() and reply.result().accepted:
                reply.result().cancel_goal_async()
        future.add_done_callback(cancel_late)
        raise
    if not goal.accepted:
        raise RuntimeError("Greeting action rejected")
    return goal, goal.get_result_async()


def _finish(action, cancel):
    result = _wait(action[1], cancel, 30.).result
    if not result.success:
        raise RuntimeError(result.message or "Greeting action failed")


class GreetingOutputs:
    def __init__(self, node, speech):
        self._speech = speech
        self._say = ActionClient(node, Speak, "speech/speak")
        self._wave = ActionClient(node, Gesture, "motion/gesture")
        self._expression = node.create_client(SetExpression, "display/set_expression")

    def block_reason(self, config):
        # Status is cached by TimedSpeech. Check action discovery only at dispatch.
        return self._speech.greeting_block(config.policy.quiet_seconds)

    def greet(self, config, text, cancel):
        blocked = self.block_reason(config)
        if blocked or cancel.is_set():
            raise RuntimeError(blocked or "Greeting cancelled")
        actions, warnings = [], []
        displayed = False
        token = ""
        try:
            if config.speech.enabled:
                started = threading.Event()
                action = _send(self._say, Speak.Goal(
                    text=text, speed=1., require_quiet=True,
                    quiet_seconds=float(config.policy.quiet_seconds)),
                    cancel, lambda _: started.set())
                actions.append(action)
                # Goal acceptance alone does not mean that Speech granted playback.
                deadline = time.monotonic() + 2.
                while not started.is_set() and not action[1].done():
                    if cancel.wait(.02) or time.monotonic() >= deadline:
                        raise RuntimeError("Speech failed to start")
                if action[1].done():
                    _finish(action, cancel)

            if config.expression.enabled and not cancel.is_set():
                try:
                    if not self._expression.service_is_ready():
                        raise RuntimeError("display unavailable")
                    if config.expression.restore_previous:
                        token = uuid.uuid4().hex
                    response = _wait(self._expression.call_async(SetExpression.Request(
                        expression=config.expression.name, temporary_id=token)), cancel, 1.)
                    if not response.success:
                        raise RuntimeError(response.message)
                    displayed = True
                except Exception as exc:
                    warnings.append(f"expression: {exc}")

            if config.motion.enabled and not cancel.is_set():
                try:
                    actions.append(_send(self._wave, Gesture.Goal(name=config.motion.gesture), cancel))
                except Exception as exc:
                    warnings.append(f"motion: {exc}")
            completed = False
            for action in actions:
                try:
                    _finish(action, cancel)
                    completed = True
                except Exception as exc:
                    warnings.append(str(exc))
            if displayed and token and not completed:
                cancel.wait(2.)
            if not completed and not displayed:
                raise RuntimeError(", ".join(warnings) or "No greeting output succeeded")
        finally:
            for goal, future in actions:
                if not future.done():
                    goal.cancel_goal_async()
            if token:
                self._expression.call_async(SetExpression.Request(temporary_id=token, restore=True))
        return ", ".join(warnings)

    def close(self):
        self._say.destroy()
        self._wave.destroy()
