from rclpy.node import Node

from acir_robot_xss.capabilities import Input
from acir_robot_xss_interfaces.msg import InputEvent, InputStatus
from acir_robot_xss_interfaces.srv import GetCapabilities

from ...common import json_text, run_node, stamp_from_float


class InputNode(Node):
    def __init__(self, config):
        super().__init__("input_node", namespace=config.namespace)
        self._input = Input(); self._input.start()
        self._event_pub = self.create_publisher(InputEvent, "input/events", 20)
        self._status_pub = self.create_publisher(InputStatus, "input/status", 10)
        self._subscription = self._input.subscribe_events(self._on_event)
        self.create_service(GetCapabilities, "input/get_capabilities", self._capabilities)
        self.create_timer(1.0 / config.status_hz, self._publish_status)

    def _on_event(self, event):
        self._event_pub.publish(InputEvent(source=event.source, input_id=event.input_id,
            key_code=event.key_code, event_type=event.event_type,
            stamp=stamp_from_float(event.timestamp), duration_ms=event.duration_ms or 0.0))

    def _capabilities(self, _, response):
        response.success = True; response.json = json_text(self._input.get_capabilities())
        return response

    def _publish_status(self):
        status = self._input.get_status()
        self._status_pub.publish(InputStatus(lifecycle=status["lifecycle"], state=status["state"],
            backend=status["backend"], device_path=status["device_path"] or "",
            device_name=status["device_name"] or "", event_count=status["event_count"],
            ignored_event_count=status["ignored_event_count"], last_error=status["last_error"]))

    def destroy_node(self):
        self._subscription.close(); self._input.close()
        return super().destroy_node()


def main(args=None):
    run_node(InputNode, args)
