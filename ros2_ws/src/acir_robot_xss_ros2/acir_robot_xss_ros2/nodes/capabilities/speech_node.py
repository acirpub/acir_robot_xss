import time

from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.node import Node

from acir_robot_xss.capabilities import Audio, Code
from acir_robot_xss.intelligence import Speech
from acir_robot_xss_interfaces.action import Speak
from acir_robot_xss_interfaces.msg import AsrResult, SpeechStatus, TimedAsrResult
from acir_robot_xss_interfaces.srv import GetCapabilities, SetAsrEnabled

from ...common import json_text, run_node, stamp_from_float


class SpeechNode(Node):
    def __init__(self, config):
        super().__init__("speech_node", namespace=config.namespace)
        self._audio = Audio()
        self._speech = Speech(self._audio)
        self._audio.start()
        try:
            self._speech.start()
        except Exception:
            self._audio.close()
            raise
        # Only the resident node primes TTS. One-shot CLI calls should not synthesize twice.
        try:
            elapsed = self._speech.warmup_tts()
            if elapsed is not None:
                self.get_logger().info(f"[TTS_WARMUP] elapsed_ms={elapsed * 1000:.1f} silent=true")
        except Exception as exc:
            self.get_logger().warning(f"[TTS_WARMUP] failed, continuing without warmup: {exc}")
        self._group = ReentrantCallbackGroup()
        self._asr_pub = self.create_publisher(AsrResult, "speech/asr", 10)
        self._timed_pub = self.create_publisher(TimedAsrResult, "speech/asr_timed", 10)
        self._status_pub = self.create_publisher(SpeechStatus, "speech/status", 10)
        self._subscription = self._speech.subscribe_asr(self._on_asr)
        self.create_service(SetAsrEnabled, "speech/set_asr_enabled", self._set_asr,
                            callback_group=self._group)
        self.create_service(GetCapabilities, "speech/get_capabilities", self._capabilities,
                            callback_group=self._group)
        self._speak = ActionServer(self, Speak, "speech/speak", execute_callback=self._execute_speak,
            goal_callback=self._speak_goal, cancel_callback=lambda _: CancelResponse.ACCEPT,
            callback_group=self._group)
        self.create_timer(1.0 / config.status_hz, self._publish_status,
                          callback_group=self._group)

    def _on_asr(self, result):
        msg = AsrResult(utterance_id=result.utterance_id, text=result.text,
                        stamp=stamp_from_float(result.timestamp))
        self._asr_pub.publish(msg)
        if self._timed_pub.get_subscription_count():
            self._timed_pub.publish(TimedAsrResult(
                result=msg, intervals=[v for pair in result.speech_intervals for v in pair]))

    def _speak_goal(self, request):
        return GoalResponse.ACCEPT if request.text.strip() else GoalResponse.REJECT

    def _execute_speak(self, goal):
        received = time.monotonic()
        output = Speak.Result()
        try:
            task = self._speech.speak(goal.request.text, goal.request.voice,
                                     goal.request.speed or 1.0,
                                     quiet_seconds=(goal.request.quiet_seconds
                                                    if goal.request.require_quiet else None))
            while not task.done:
                if goal.is_cancel_requested:
                    task.cancel()
                goal.publish_feedback(Speak.Feedback(state=task.feedback or "SYNTHESIZING"))
                time.sleep(.05)
            result = task.wait()
            if goal.request.require_quiet and task.pcm_ready is not None:
                # No logging on the PortAudio callback thread. Its timestamp is
                # available when synchronous playback finishes.
                first = task.first_buffer
                buffer_ms = "na" if first is None else f"{first * 1000:.1f}"
                delay_ms = "na" if first is None else f"{(first - received) * 1000:.1f}"
                self.get_logger().info(
                    f"[TTS_TIMING] request_ms={received * 1000:.1f} "
                    f"synth_ms={(task.pcm_ready - task.synthesis_started) * 1000:.1f} "
                    f"pcm_ready_ms={task.pcm_ready * 1000:.1f} first_buffer_ms={buffer_ms} "
                    f"request_to_buffer_ms={delay_ms} result={result.code.name}"
                )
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
            result = self._speech.set_asr_enabled(request.enabled)
            response.success = result.code == Code.OK; response.message = result.message
        except Exception as exc:
            response.success = False; response.message = str(exc)
        return response

    def _capabilities(self, _, response):
        try:
            response.json = json_text(self._speech.get_capabilities()); response.success = True
        except Exception as exc:
            response.message = str(exc)
        return response

    def _publish_status(self):
        status = self._speech.get_status()
        age = status.get("last_audio_age")
        self._status_pub.publish(SpeechStatus(
            lifecycle=status["lifecycle"], asr_state=status["asr_state"],
            speech_active=status["speech_active"], quiet_seconds=status["quiet_seconds"],
            speak_state=status["speak_state"], last_audio_age=-1.0 if age is None else age,
            dropped_blocks=status["dropped_blocks"], input_status=status["input_status"],
            last_error=status["last_error"]))

    def destroy_node(self):
        self._subscription.close()
        self._speak.destroy()
        self._speech.close()
        self._audio.close()
        return super().destroy_node()


def main(args=None):
    run_node(SpeechNode, args)
