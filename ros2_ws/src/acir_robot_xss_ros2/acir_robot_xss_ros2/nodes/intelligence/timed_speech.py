"""Consume same-host utterance timing; speech_node retains exclusive PCM capture."""
import time

from acir_robot_xss.capabilities._support import Events
from acir_robot_xss.intelligence.speech import AsrResult
from acir_robot_xss_interfaces.msg import SpeechStatus, TimedAsrResult


class TimedSpeech:
    def __init__(self, node):
        self._events = Events()
        self._last = None
        self._last_asr = float("-inf")
        self._status = node.create_subscription(SpeechStatus, "speech/status", self._receive, 1)
        self._asr = node.create_subscription(TimedAsrResult, "speech/asr_timed", self._deliver, 5)

    def _receive(self, msg):
        self._last = time.monotonic(), msg

    def get_status(self):
        last = self._last
        if last and time.monotonic() - last[0] <= 2.:
            msg = last[1]
            if msg.lifecycle == "READY" and msg.asr_state in ("LISTENING", "RECOGNIZING", "SUPPRESSED"):
                return {"speak_state": msg.speak_state}
        return {"speak_state": "UNAVAILABLE"}

    def greeting_block(self, quiet_seconds):
        now, last = time.monotonic(), self._last
        if not last or now - last[0] > 2.:
            return "speech_unavailable"
        msg = last[1]
        if (msg.speech_active or msg.asr_state == "RECOGNIZING"
                or now - self._last_asr < quiet_seconds):
            return "user_speaking"
        if msg.lifecycle != "READY" or msg.asr_state != "LISTENING" or msg.speak_state != "IDLE":
            return "speech_busy"
        return "" if msg.quiet_seconds >= quiet_seconds else "waiting_for_quiet"

    def require_ready(self):
        if self._asr.get_publisher_count() != 1 or self.get_status()["speak_state"] == "UNAVAILABLE":
            raise RuntimeError("Expected one ready speech_node with ASR and speech/asr_timed")

    def _deliver(self, msg):
        if len(msg.intervals) % 2 or self.get_status()["speak_state"] == "UNAVAILABLE":
            return
        self._last_asr = time.monotonic()
        result = msg.result
        spans = tuple(zip(msg.intervals[::2], msg.intervals[1::2]))
        self._events.publish(AsrResult(result.utterance_id, result.text,
                                       result.stamp.sec + 1e-9 * result.stamp.nanosec, spans))

    def subscribe_asr(self, callback):
        return self._events.subscribe(callback, capacity=5)

    def close(self):
        self._events.close()
