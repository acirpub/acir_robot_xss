from rclpy.node import Node

from acir_robot_xss.capabilities import Code, Display
from acir_robot_xss_interfaces.msg import DisplayStatus
from acir_robot_xss_interfaces.srv import (ClearText, GetCapabilities, SetExpression,
                                            SetIcon, SetText)

from ...common import json_text, run_node


class DisplayNode(Node):
    def __init__(self, config):
        super().__init__("display_node", namespace=config.namespace)
        self._display = Display(); self._display.start()
        self._temporary = None
        self._status_pub = self.create_publisher(DisplayStatus, "display/status", 10)
        self.create_service(SetExpression, "display/set_expression", self._set_expression)
        self.create_service(SetText, "display/set_text", self._set_text)
        self.create_service(SetIcon, "display/set_icon", self._set_icon)
        self.create_service(ClearText, "display/clear_text", self._clear_text)
        self.create_service(GetCapabilities, "display/get_capabilities", self._capabilities)
        self.create_timer(1.0 / config.status_hz, self._publish_status)

    @staticmethod
    def _reply(response, operation):
        try:
            result = operation()
            response.success = result.code == Code.OK; response.message = result.message
        except Exception as exc:
            response.success = False; response.message = str(exc)
        return response

    def _set_expression(self, request, response):
        # The default mutually exclusive service group serializes changes and restores.
        if request.restore:
            if not self._temporary or request.temporary_id != self._temporary[0]:
                response.success = True
                return response
            expression = self._temporary[1]
        else:
            expression = request.expression
        previous = self._display.get_status()["expression"]
        self._reply(response, lambda: self._display.set_expression(expression))
        if response.success:
            self._temporary = ((request.temporary_id, previous)
                               if request.temporary_id and not request.restore else None)
        return response

    def _set_text(self, request, response):
        return self._reply(response, lambda: self._display.set_text(
            request.region, request.text, request.duration, request.alignment or "left"))

    def _set_icon(self, request, response):
        return self._reply(response, lambda: self._display.set_icon(request.position, request.icon))

    def _clear_text(self, request, response):
        return self._reply(response, lambda: self._display.clear_text(request.region))

    def _capabilities(self, _, response):
        response.success = True; response.json = json_text(self._display.get_capabilities())
        return response

    def _publish_status(self):
        status = self._display.get_status(); size = status["render_size"]
        self._status_pub.publish(DisplayStatus(ready=status["ready"], expression=status["expression"],
            width=size[0], height=size[1], last_error=status["last_error"]))

    def destroy_node(self):
        self._display.close()
        return super().destroy_node()


def main(args=None):
    run_node(DisplayNode, args)
