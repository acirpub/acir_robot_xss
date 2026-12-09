"""Persistent ROS 2 client version of the dialogue robot example."""
from __future__ import annotations

import argparse
import importlib.util
import logging
from pathlib import Path
import queue
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[2]
try:
    from acir_robot_xss.capabilities.types import Code, Result
    from acir_robot_xss.cli.client_factory import CliConfig, create_client
except ModuleNotFoundError as exc:
    if not exc.name or not exc.name.startswith("acir_robot_xss"):
        raise
    package_spec = importlib.util.spec_from_file_location(
        "acir_robot_xss",
        ROOT / "src" / "__init__.py",
        submodule_search_locations=[str(ROOT / "src")],
    )
    if package_spec is None or package_spec.loader is None:
        raise RuntimeError("Unable to bootstrap acir_robot_xss from the source tree")
    package = importlib.util.module_from_spec(package_spec)
    sys.modules[package_spec.name] = package
    package_spec.loader.exec_module(package)
    from acir_robot_xss.capabilities.types import Code, Result
    from acir_robot_xss.cli.client_factory import CliConfig, create_client

try:
    from .direct_dialogue_robot import DialogueRobot
except ImportError:
    from direct_dialogue_robot import DialogueRobot

log = logging.getLogger("ros2_dialogue_robot")


class RosDisplay:
    """Display facade that does not make the example sleep for text duration."""

    def __init__(self, client, capabilities):
        self.client = client
        self.capabilities = capabilities

    def get_capabilities(self):
        return self.capabilities

    def set_expression(self, expression):
        service = self.client.service_types.SetExpression
        response = self.client.runtime.call(
            service, "display/set_expression", service.Request(expression=expression)
        )
        return self.client._response(response)

    def set_text(self, region, text, duration=0, alignment="left"):
        service = self.client.service_types.SetText
        response = self.client.runtime.call(
            service,
            "display/set_text",
            service.Request(region=region, text=text, duration=float(duration),
                            alignment=alignment),
        )
        return self.client._response(response)


class RosActions:
    def __init__(self, client, gestures):
        self.client = client
        self.available = set(gestures) | {"none"}

    def zero_all(self, *_args, **_kwargs):
        if "reset" in self.available:
            return self.client.gesture("reset")
        return Result(Code.OK)

    def run(self, action, angle=None, **_kwargs):
        if action == "none":
            return Result(Code.OK)
        if action not in self.available:
            raise RuntimeError(f"Action is unavailable through ROS 2: {action}")
        return self.client.gesture(action, angle)


class Ros2DialogueRobot(DialogueRobot):
    """Reuse dialogue policy while replacing direct hardware ownership with ROS 2."""

    def __init__(self, config_path, *, no_display=False, no_motion=False, no_input=False):
        super().__init__(config_path, no_display=no_display, no_motion=no_motion,
                         no_input=no_input)
        self.robot = None
        self._stop = threading.Event()
        self._event_threads = []
        self._speech_active = False
        self._speech_interrupted = threading.Event()

    def start(self):
        cli_config = CliConfig.load()
        if cli_config.backend != "ros2":
            raise RuntimeError(
                "ROS 2 dialogue example requires configs/cli/config.yaml: cli.backend: ros2"
            )
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.robot = create_client(cli_config)
        try:
            capabilities = self.robot.capabilities()
            if self.enable_display:
                if "display" not in capabilities:
                    raise RuntimeError("display_node is disabled or unavailable")
                self.display = RosDisplay(self.robot, capabilities["display"])
            if self.enable_motion:
                if "motion" not in capabilities:
                    raise RuntimeError("motion_node is disabled or unavailable")
                self.actions = RosActions(
                    self.robot, capabilities["motion"].get("gestures", [])
                )
                if self.zero_on_start:
                    self.actions.zero_all()
            else:
                self.actions = RosActions(self.robot, [])

            self._event_threads.append(threading.Thread(
                target=self._asr_loop, name="dialogue-ros2-asr", daemon=True
            ))
            if self.enable_input:
                self._event_threads.append(threading.Thread(
                    target=self._input_loop, name="dialogue-ros2-input", daemon=True
                ))
            for thread in self._event_threads:
                thread.start()
            self._show_listening()
        except BaseException:
            self.close()
            raise

    def close(self):
        self._stop.set()
        with self._speech_guard:
            active = self._speech_active
        if active and self.robot is not None:
            self.robot.cancel_active_actions()
        with self._ui_guard:
            self._ui_epoch += 1
            if self._ui_timer:
                self._ui_timer.cancel()
                self._ui_timer = None
        for thread in self._event_threads:
            thread.join(1.5)
        self._event_threads.clear()
        if self.robot is not None:
            self.robot.close()
            self.robot = None

    def _asr_loop(self):
        while not self._stop.is_set():
            try:
                self.robot.listen(False, .5, callback=self._on_asr_text)
            except Exception:
                if not self._stop.is_set():
                    log.exception("ROS 2 ASR subscription failed; retrying")
                    self._stop.wait(.5)

    def _on_asr_text(self, text):
        try:
            self.asr_queue.put_nowait(str(text).strip())
        except queue.Full:
            log.warning("ASR queue full; dropping utterance")

    def _input_loop(self):
        while not self._stop.is_set():
            try:
                self.robot.input_events(once=False, timeout=.5, callback=self._on_ros_input)
            except Exception:
                if not self._stop.is_set():
                    log.exception("ROS 2 input subscription failed; retrying")
                    self._stop.wait(.5)

    def _on_ros_input(self, event):
        if event.event_type != "pressed":
            return
        if self.input_bindings.get(event.input_id) != "interrupt_and_listen":
            return
        with self._speech_guard:
            active = self._speech_active
        if not active:
            return
        self._speech_interrupted.set()
        cancelled = self.robot.cancel_active_actions()
        log.info("Requested cancellation of %d ROS action(s) for input=%s",
                 cancelled, event.input_id)
        self._show_interrupted_listening()

    def perform(self, decision):
        ui_epoch = self._next_ui_epoch()
        if self.display:
            try:
                self.display.set_expression(decision.expression)
                self.display.set_text("top", self.speaking_text, 0, "center")
                self.display.set_text("bottom", decision.reply, 0)
            except Exception:
                log.exception("ROS 2 display update failed; continuing with speech")

        action_error = []

        def move():
            try:
                self.actions.run(decision.action, decision.angle_deg,
                                 bypass_cooldown=decision.explicit_action)
            except Exception as exc:
                action_error.append(str(exc))
                log.exception("ROS 2 gesture skipped")

        worker = threading.Thread(target=move, name="dialogue-ros2-gesture")
        worker.start()
        self._speech_interrupted.clear()
        with self._speech_guard:
            self._speech_active = True
        try:
            result = self.robot.say(
                decision.reply, timeout=self.speech_config.max_speak_seconds + 5
            )
        except Exception:
            if self._speech_interrupted.is_set():
                result = Result(Code.CANCELLED, "Playback cancelled")
            else:
                raise
        finally:
            with self._speech_guard:
                self._speech_active = False

        worker.join(10)
        if worker.is_alive():
            log.error("ROS 2 gesture did not finish within 10 seconds")
        if result.code == Code.CANCELLED:
            self._show_interrupted_listening()
            return result
        if result.code != Code.OK:
            raise RuntimeError(f"TTS failed: {result.message}")
        if self.display:
            try:
                duration = self.spoken_text_duration
                self.display.set_text("top", self.speaking_text, duration, "center")
                self.display.set_text("bottom", decision.reply, duration)
                self._schedule_listening(ui_epoch)
            except Exception:
                log.exception("Failed to apply ROS 2 post-speech text expiry")
        if action_error:
            log.warning("Reply succeeded but gesture failed: %s", action_error[0])
        return result


def main():
    parser = argparse.ArgumentParser(
        description="Persistent ROS 2 ASR + online LLM + expression/motion + TTS example"
    )
    parser.add_argument("--config", type=Path,
                        default=Path(__file__).with_name("dialogue_robot_config.yaml"))
    parser.add_argument("--no-display", action="store_true")
    parser.add_argument("--no-motion", action="store_true")
    parser.add_argument("--no-input", action="store_true")
    parser.add_argument("--once-text", default="")
    parser.add_argument("--log-level", default="INFO",
                        choices=("DEBUG", "INFO", "WARNING", "ERROR"))
    args = parser.parse_args()
    logging.basicConfig(level=getattr(logging, args.log_level),
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    robot = Ros2DialogueRobot(args.config, no_display=args.no_display,
                              no_motion=args.no_motion, no_input=args.no_input)
    try:
        robot.start()
        robot.run(args.once_text)
        return 0
    except KeyboardInterrupt:
        print("\nInterrupted.", flush=True)
        return 130
    finally:
        robot.close()


if __name__ == "__main__":
    raise SystemExit(main())
