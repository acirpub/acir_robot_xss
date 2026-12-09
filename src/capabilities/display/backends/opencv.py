"""Display backend. Select monitor once; never recreate windows for size mismatch."""
import logging
import os
import re
import subprocess


log = logging.getLogger(__name__)


def _uniformly_scaled(expected_w, expected_h, actual_w, actual_h, tolerance=.02):
    """Recognize Qt logical-pixel geometry for a physical-pixel XRandR mode."""
    if min(expected_w, expected_h, actual_w, actual_h) <= 0:
        return False
    scale_x = actual_w / expected_w
    scale_y = actual_h / expected_h
    return abs(scale_x - scale_y) <= tolerance


def monitor_rectangle(index, output_name=None):
    monitors = []
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (OSError, AttributeError):
            pass
        def visit(handle, dc, rect, data):
            r = rect.contents
            monitors.append((r.left, r.top, r.right-r.left, r.bottom-r.top))
            return 1
        callback = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HMONITOR, wintypes.HDC,
                                    ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)(visit)
        if not ctypes.windll.user32.EnumDisplayMonitors(None, None, callback, 0):
            raise OSError("Cannot enumerate Windows monitors")
        if output_name:
            raise ValueError("Use monitor_index on Windows, not an X11 output_name")
    else:
        # A Wayland desktop may still expose a fully usable XWayland DISPLAY.
        # Test the capability we actually need instead of rejecting the whole
        # session solely because XDG_SESSION_TYPE says "wayland".
        if not os.environ.get("DISPLAY"):
            raise OSError("X11/XWayland DISPLAY is unavailable")
        try:
            result = subprocess.run(
                ["xrandr", "--query"],
                check=True,
                capture_output=True,
                text=True,
                timeout=3,
            )
        except (FileNotFoundError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            raise OSError("Cannot query X11/XWayland displays with xrandr") from exc
        named = []
        for line in result.stdout.splitlines():
            match = re.match(r"^(\S+) connected(?: primary)? (\d+)x(\d+)\+(-?\d+)\+(-?\d+)", line)
            if match:
                name, w, h, x, y = match.groups()
                named.append((name, (int(x), int(y), int(w), int(h))))
        if output_name:
            matches = [rect for name, rect in named if name == output_name]
            if len(matches) != 1:
                raise OSError(f"Configured display is unavailable: {output_name}")
            return matches[0]
        monitors = [rect for _, rect in named]
    if not 0 <= index < len(monitors):
        raise OSError(f"Monitor index {index} unavailable ({len(monitors)} monitors)")
    return monitors[index]


class OpenCVDisplay:
    """Call open/present/close on one GUI thread. Embedders may inject a GUI backend."""
    def __init__(self, config):
        self.config = config
        self.name = "ACIR XSS Display"
        self.opened = False
        self._fullscreen_requested = False
        self._fullscreen_checks = 0

    def open(self):
        import cv2
        x, y, w, h = monitor_rectangle(self.config.monitor_index, self.config.output_name)
        self.rect = (x, y, w, h)
        # WINDOW_GUI_NORMAL adds an OpenCV toolbar on Qt builds.  The robot
        # display is content-only, so use a plain resizable window.
        cv2.namedWindow(self.name, cv2.WINDOW_NORMAL)
        self.opened = True
        cv2.resizeWindow(self.name, w, h)
        cv2.moveWindow(self.name, x, y)

    def get_size(self):
        if not self.opened:
            raise OSError("Display not opened")
        return self.rect[2], self.rect[3]

    def present(self, image):
        import cv2
        if not self.opened:
            raise OSError("Display not opened")
        _, _, w, h = self.rect
        cv2.imshow(self.name, cv2.resize(image, (w, h)))
        cv2.waitKey(1)
        if self.config.fullscreen and not self._fullscreen_requested:
            # Qt/GNOME ignores a fullscreen request made before the native X11
            # window has been mapped. imshow+waitKey above maps the first frame.
            cv2.setWindowProperty(self.name, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)
            self._fullscreen_requested = True
            cv2.waitKey(1)
        if self.config.fullscreen and self._fullscreen_checks >= 0:
            self._fullscreen_checks += 1
            try:
                _, _, actual_w, actual_h = cv2.getWindowImageRect(self.name)
            except (AttributeError, cv2.error):
                # Older OpenCV lacks image-rectangle inspection. Property
                # verification is weaker but still prevents repeated requests.
                if cv2.getWindowProperty(self.name, cv2.WND_PROP_FULLSCREEN) >= .5:
                    self._fullscreen_checks = -1
            else:
                if abs(actual_w - w) <= 2 and abs(actual_h - h) <= 2:
                    self._fullscreen_checks = -1
                elif (
                    cv2.getWindowProperty(self.name, cv2.WND_PROP_FULLSCREEN) >= .5
                    and _uniformly_scaled(w, h, actual_w, actual_h)
                ):
                    # XRandR reports physical pixels while Qt High-DPI may
                    # report the image rectangle in logical pixels.  A
                    # confirmed fullscreen state plus uniform scaling is valid.
                    log.info(
                        "Fullscreen active with Qt logical-pixel scaling: physical=%dx%d logical=%dx%d",
                        w, h, actual_w, actual_h,
                    )
                    self._fullscreen_checks = -1
                elif self._fullscreen_checks in {5, 10}:
                    # A mapped window manager may need a repeated EWMH request.
                    cv2.setWindowProperty(self.name, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)
                elif self._fullscreen_checks >= 25:
                    # A window manager may refuse or virtualize fullscreen.
                    # Keep the display capability alive and report the degraded
                    # geometry once instead of terminating the robot app.
                    log.error(
                        "Fullscreen request not applied: expected %dx%d, got %dx%d; continuing with current window geometry",
                        w, h, actual_w, actual_h,
                    )
                    self._fullscreen_checks = -1
        if cv2.getWindowProperty(self.name, cv2.WND_PROP_VISIBLE) < 1:
            raise OSError("Display window was closed")

    def close(self):
        if self.opened:
            import cv2
            cv2.destroyWindow(self.name)
            self.opened = False
