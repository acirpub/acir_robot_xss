"""Platform-independent checks for X11/XWayland display discovery."""
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from capabilities.display.backends.opencv import monitor_rectangle


class DisplayBackendTests(unittest.TestCase):
    def test_wayland_session_uses_working_xwayland_display(self):
        environment = {
            "DISPLAY": ":0",
            "WAYLAND_DISPLAY": "wayland-0",
            "XDG_SESSION_TYPE": "wayland",
        }
        completed = subprocess.CompletedProcess(
            ["xrandr", "--query"],
            0,
            stdout=(
                "Display 0: minimum 16 x 16, current 800 x 480, maximum 32767 x 32767\n"
                "HDMI-2 connected primary 800x480+0+0 (normal left inverted right x axis y axis)\n"
            ),
            stderr="",
        )
        fake_os = SimpleNamespace(name="posix", environ=environment)
        with patch("capabilities.display.backends.opencv.os", fake_os), patch(
            "capabilities.display.backends.opencv.subprocess.run", return_value=completed
        ) as query:
            self.assertEqual(monitor_rectangle(0, "HDMI-2"), (0, 0, 800, 480))
        query.assert_called_once_with(
            ["xrandr", "--query"],
            check=True,
            capture_output=True,
            text=True,
            timeout=3,
        )

    def test_missing_display_fails_before_xrandr(self):
        fake_os = SimpleNamespace(name="posix", environ={"XDG_SESSION_TYPE": "wayland"})
        with patch("capabilities.display.backends.opencv.os", fake_os), patch(
            "capabilities.display.backends.opencv.subprocess.run"
        ) as query:
            with self.assertRaisesRegex(OSError, "DISPLAY is unavailable"):
                monitor_rectangle(0)
        query.assert_not_called()

    def test_xrandr_failure_has_backend_context(self):
        fake_os = SimpleNamespace(name="posix", environ={"DISPLAY": ":0"})
        failure = subprocess.CalledProcessError(1, ["xrandr", "--query"])
        with patch("capabilities.display.backends.opencv.os", fake_os), patch(
            "capabilities.display.backends.opencv.subprocess.run", side_effect=failure
        ):
            with self.assertRaisesRegex(OSError, "X11/XWayland displays"):
                monitor_rectangle(0)


if __name__ == "__main__":
    unittest.main()
