import time

from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.node import Node

from acir_robot_xss.capabilities import Code, Voice
from acir_robot_xss_interfaces.action import Speak
from acir_robot_xss_interfaces.msg import AsrResult, VoiceStatus
from acir_robot_xss_interfaces.srv import GetCapabilities, SetAsrEnabled

from .common import json_text, run_node, stamp_from_float


class VoiceNode(Node):
    def __init__(self, config):
        super().__init__("voice_node", namespace=config.namespace)
        self._voice = Voice()
        self._voice.start()
        self._group = ReentrantCallbackGroup()
        self._asr_pub = self.create_publisher(AsrResult, "voice/asr", 10)
        self._status_pub = self.create_publisher(VoiceStatus, "voice/status", 10)
        self._subscription = self._voice.subscribe_asr(self._on_asr)
        self.create_service(SetAsrEnabled, "voice/set_asr_enabled", self._set_asr,
                            callback_group=self._group)
        self.create_service(GetCapabilities, "voice/get_capabilities", self._capabilities,
                            callback_group=self._group)
        self._speak = ActionServer(self, Speak, "voice/speak", execute_callback=self._execute_speak,
            goal_callback=self._speak_goal, cancel_callback=lambda _: CancelResponse.ACCEPT,
            callback_group=self._group)
        self.create_timer(1.0 / config.status_hz, self._publish_status,
                          callback_group=self._group)

    def _on_asr(self, result):
        self._asr_pub.publish(AsrResult(utterance_id=result.utterance_id, text=result.text,
                                       stamp=stamp_from_float(result.timestamp)))

    def _speak_goal(self, request):
        return GoalResponse.ACCEPT if request.text.strip() else GoalResponse.REJECT

    def _execute_speak(self, goal):
        output = Speak.Result()
        try:
            task = self._voice.speak(goal.request.text, goal.request.voice,
                                     goal.request.speed or 1.0)
            while not task.done:
                if goal.is_cancel_requested:
                    task.cancel()
                goal.publish_feedback(Speak.Feedback(state=task.feedback or "SYNTHESIZING"))
                time.sleep(.05)
            result = task.wait()
            output.success = result.code == Code.OK
            output.message = result.message
            if result.code == Code.CANCELLED:
                goal.canceled()
            elif output.success:
                goal.succeed()
            else:
                goal.abort()
        except Exception as exc:
            output.message = str(exc); goal.abort()
        return output

    def _set_asr(self, request, response):
        try:
            result = self._voice.set_asr_enabled(request.enabled)
            response.success = result.code == Code.OK; response.message = result.message
        except Exception as exc:
            response.success = False; response.message = str(exc)
        return response

    def _capabilities(self, _, response):
        try:
            response.json = json_text(self._voice.get_capabilities()); response.success = True
        except Exception as exc:
            response.message = str(exc)
        return response

    def _publish_status(self):
        status = self._voice.get_status()
        age = status.get("last_audio_age")
        self._status_pub.publish(VoiceStatus(
            lifecycle=status["lifecycle"], asr_state=status["asr_state"],
            speak_state=status["speak_state"], last_audio_age=-1.0 if age is None else age,
            dropped_blocks=status["dropped_blocks"], input_status=status["input_status"],
            last_error=status["last_error"]))

    def destroy_node(self):
        self._subscription.close()
        self._speak.destroy()
        self._voice.close()
        return super().destroy_node()


def main(args=None):
    run_node(VoiceNode, args)
