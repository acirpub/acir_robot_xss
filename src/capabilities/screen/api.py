from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path
import logging
import os
import queue
import shutil
import threading
import time
from .._support import Capability, DeviceLock, config_path, config_values, positive, relative_path
from ..types import CapabilityError, Code, Result


log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ScreenConfig:
    catalog: str
    font: str
    default_expression: str = "neutral"
    width: int = 800
    height: int = 480
    font_size: int = 26
    monitor_index: int = 0
    output_name: str | None = None
    fullscreen: bool = True
    request_timeout: float = 5
    default_text_duration: float = 0
    backend: str = "auto"
    player_executable: str = "mpv"

    def __post_init__(self):
        if min(self.width, self.height, self.font_size) <= 0 or self.monitor_index < 0:
            raise ValueError("Invalid screen geometry")
        positive(self.request_timeout, "request_timeout")
        positive(self.default_text_duration, "default_text_duration", allow_zero=True)
        if self.backend not in {"auto", "mpv", "opencv"}:
            raise ValueError("screen backend must be auto, mpv, or opencv")
        if not self.player_executable:
            raise ValueError("player_executable must not be empty")

    @classmethod
    def from_yaml(cls, path):
        base, data = config_values(path)
        for key in ("catalog", "font"):
            data[key] = str(relative_path(base, data[key]))
        return cls(**data)


class Screen(Capability):
    def __init__(self, config=None, *, display_factory=None, player_factory=None):
        super().__init__()
        self.config = config or ScreenConfig.from_yaml(config_path("screen"))
        self._display_factory = display_factory
        self._player_factory = player_factory
        # Conservative desktop-wide identity: monitor index and connector names
        # can refer to the same physical panel. Prevent alias bypass.
        self._device_lock = DeviceLock("screen:desktop")
        self._commands = queue.Queue(32)
        self._stop = threading.Event()
        self._thread = None
        self._texts, self._icons = {}, {}
        self._expression = ""
        self._render_size = (self.config.width, self.config.height)
        self._close_error = None
        self._catalog = {"expressions": {}, "icons": {}}
        self._active_backend = None

    def start(self):
        with self._guard:
            if self.state == "READY":
                return
            if self._thread and self._thread.is_alive():
                raise CapabilityError(Code.BUSY, "Screen worker still alive")
            base, catalog = config_values(self.config.catalog)
            self._catalog = {kind: {name: relative_path(base, path) for name, path in catalog.get(kind, {}).items()}
                             for kind in ("expressions", "icons")}
            if self.config.default_expression not in self._catalog["expressions"]:
                raise ValueError("Default expression missing from catalogue")
            if not Path(self._catalog["expressions"][self.config.default_expression]).is_file():
                raise FileNotFoundError(self._catalog["expressions"][self.config.default_expression])
            if not Path(self.config.font).is_file():
                raise FileNotFoundError(self.config.font)
            self._device_lock.acquire()
            self._stop.clear(); self._texts.clear(); self._icons.clear()
            self._close_error = None
            self.state = "STARTING"
            ready = Future()
            self._thread = threading.Thread(target=self._render, args=(ready,), daemon=True, name="screen-gui")
            self._thread.start()
        try:
            ready.result(self.config.request_timeout)
        except Exception:
            self.close()
            raise

    def _request(self, operation, *args):
        future = Future()
        with self._guard:
            self._require_ready()
            try:
                self._commands.put_nowait((operation, args, future))
            except queue.Full as exc:
                raise CapabilityError(Code.BUSY, "Screen request queue full") from exc
        try:
            return future.result(self.config.request_timeout)
        except TimeoutError:
            # Unstarted operations are cancelled. If rendering already started,
            # caller must inspect status: timeout does not prove non-execution.
            future.cancel()
            raise

    def set_expression(self, expression):
        return self._request("expression", expression)

    def set_text(self, region, text, duration=None, alignment="left"):
        if region not in {"top", "bottom"} or not isinstance(text, str):
            raise CapabilityError(Code.INVALID_ARGUMENT, "Unknown region or non-text value")
        if alignment not in {"left", "center", "right"}:
            raise CapabilityError(Code.INVALID_ARGUMENT, "Unknown text alignment")
        duration = self.config.default_text_duration if duration is None else duration
        positive(duration, "duration", allow_zero=True)
        return self._request("text", region, text, float(duration), alignment)

    def clear_text(self, region):
        if region not in {"top", "bottom", "all"}:
            raise CapabilityError(Code.INVALID_ARGUMENT, "Unknown text region")
        return self._request("clear_text", region)

    def set_icon(self, position, icon):
        if position not in {"top_left", "top_right"}:
            raise CapabilityError(Code.UNSUPPORTED, "Unknown icon position")
        return self._request("icon", position, icon)

    def _layout(self, text, font, width, height, margin, line_gap):
        if len(text) > 2000:
            raise CapabilityError(Code.OUT_OF_RANGE, "Text exceeds maximum length")
        available_width = width - 2 * margin
        lines, line = [], ""
        for char in text:
            if char == "\n":
                lines.append(line); line = ""; continue
            if font.getlength(line + char) > available_width:
                lines.append(line); line = char
            else:
                line += char
        lines.append(line)
        if len(lines) * (font.size + line_gap) > height // 3:
            raise CapabilityError(Code.OUT_OF_RANGE, "Text cannot fit configured region")
        return lines

    def _select_backend(self):
        # Injected displays are the lightweight, platform-independent test and
        # embedding seam for the legacy compositor.
        if self._display_factory is not None:
            return "opencv"
        if self.config.backend == "opencv":
            return "opencv"
        if self.config.backend == "auto" and self._catalog["icons"]:
            log.warning(
                "Bitmap icons are configured; using the OpenCV screen backend"
            )
            return "opencv"
        if self._player_factory is not None:
            return "mpv"
        # The subprocess backend currently uses AF_UNIX JSON IPC. Keep native
        # Windows on the existing OpenCV path until named-pipe IPC is added.
        if os.name != "nt" and shutil.which(self.config.player_executable):
            return "mpv"
        if self.config.backend == "mpv":
            raise FileNotFoundError(
                f"Screen player not found: {self.config.player_executable}"
            )
        log.warning(
            "mpv is unavailable; falling back to the higher-CPU OpenCV screen backend"
        )
        return "opencv"

    def _render(self, ready):
        try:
            self._active_backend = self._select_backend()
        except Exception as exc:
            self.state, self.last_error = "ERROR", str(exc)
            ready.set_exception(exc)
            return
        if self._active_backend == "mpv":
            self._render_mpv(ready)
        else:
            self._render_opencv(ready)

    @staticmethod
    def _ass_escape(text):
        # Avoid interpreting caller text as ASS override tags. Newlines are the
        # only formatting preserved intentionally.
        return str(text).replace("\\", "＼").replace("{", "｛").replace("}", "｝").replace("\n", r"\N")

    def _ass_overlay(self, width, height, font_size, margin, edge, line_gap):
        events = []
        font_name = Path(self.config.font).stem
        for region, (lines, _duration, _expiry, alignment) in self._texts.items():
            horizontal = {"left": 1, "center": 2, "right": 3}[alignment]
            align = horizontal + (6 if region == "top" else 0)
            x = margin if alignment == "left" else width - margin if alignment == "right" else width / 2
            y = edge if region == "top" else height - edge
            text = r"\N".join(self._ass_escape(line) for line in lines)
            tags = (
                rf"{{\an{align}\pos({x:.0f},{y:.0f})\fn{font_name}\fs{font_size}"
                rf"\bord{max(1, round(font_size / 26))}\shad0\1c&HFFFFFF&\3c&H000000&"
                rf"\fsp0\q2}}"
            )
            # For mpv's ass-events format every newline is already converted
            # to one Dialogue event; only its Text field belongs here.
            events.append(tags + text)
        return "\n".join(events)

    def _render_mpv(self, ready):
        player = pending = None
        try:
            from PIL import ImageFont
            if self._player_factory is None:
                from .player import MpvPlayer
                player = MpvPlayer(self.config)
            else:
                player = self._player_factory(self.config)
            initial = self._catalog["expressions"][self.config.default_expression]
            player.open(initial)
            width, height = player.get_size()
            self._render_size = (int(width), int(height))
            scale = min(width / self.config.width, height / self.config.height)
            font_size = max(1, round(self.config.font_size * scale))
            margin = max(1, round(80 * scale))
            edge = max(1, round(12 * scale))
            line_gap = max(1, round(6 * scale))
            font = ImageFont.truetype(self.config.font, font_size)
            self._expression = self.config.default_expression
            player.set_overlay("", width, height)
            self.state = "READY"
            ready.set_result(None)

            while not self._stop.is_set():
                now = time.monotonic()
                changed = False
                for region, (_lines, _duration, expiry, _alignment) in tuple(self._texts.items()):
                    if expiry is not None and expiry != float("inf") and now >= expiry:
                        self._texts.pop(region, None)
                        changed = True
                expiries = [value[2] for value in self._texts.values()
                            if value[2] is not None and value[2] != float("inf")]
                timeout = min(.5, max(0, min(expiries) - now)) if expiries else .5
                try:
                    operation, args, pending = self._commands.get(timeout=timeout)
                except queue.Empty:
                    operation = None
                if operation and not pending.set_running_or_notify_cancel():
                    pending = None
                    operation = None
                if operation:
                    try:
                        if operation == "expression":
                            name, = args
                            path = self._catalog["expressions"].get(name)
                            if path is None:
                                raise CapabilityError(Code.UNSUPPORTED, f"Unknown expression: {name}")
                            if not Path(path).is_file():
                                raise CapabilityError(Code.DEVICE_ERROR, f"Expression file missing: {path}")
                            if name != self._expression:
                                player.load(path)
                                self._expression = name
                        elif operation == "text":
                            region, text, duration, alignment = args
                            lines = self._layout(text, font, width, height, margin, line_gap) if text else []
                            expiry = time.monotonic() + duration if duration else float("inf")
                            self._texts[region] = (lines, duration, expiry, alignment)
                            changed = True
                        elif operation == "clear_text":
                            region, = args
                            if region == "all":
                                self._texts.clear()
                            else:
                                self._texts.pop(region, None)
                            changed = True
                        elif operation == "icon":
                            position, name = args
                            if not name:
                                self._icons.pop(position, None)
                            else:
                                path = self._catalog["icons"].get(name)
                                if path is None:
                                    raise CapabilityError(Code.UNSUPPORTED, f"Unknown icon: {name}")
                                raise CapabilityError(
                                    Code.UNSUPPORTED,
                                    "Bitmap icons require the opencv screen backend",
                                )
                    except Exception as exc:
                        pending.set_exception(exc)
                        pending = None
                if changed:
                    player.set_overlay(
                        self._ass_overlay(width, height, font_size, margin, edge, line_gap),
                        width,
                        height,
                    )
                if pending:
                    pending.set_result(Result())
                    pending = None
                if not player.alive():
                    raise OSError("mpv screen player exited unexpectedly")
        except Exception as exc:
            self.state, self.last_error = "ERROR", str(exc)
            if not ready.done():
                ready.set_exception(exc)
            if pending and not pending.done():
                pending.set_exception(exc)
        finally:
            if player is not None:
                try:
                    player.close()
                except Exception as exc:
                    self._close_error = exc
            while True:
                try:
                    _, _, future = self._commands.get_nowait()
                    if not future.done():
                        future.set_exception(CapabilityError(Code.NOT_READY, "Screen stopped"))
                except queue.Empty:
                    break

    def _render_opencv(self, ready):
        display = capture = None
        pending = None
        try:
            import cv2
            from PIL import Image, ImageDraw, ImageFont
            if self._display_factory is None:
                from .display import OpenCVDisplay
                display = OpenCVDisplay(self.config)
            else:
                display = self._display_factory(self.config)
            display.open()
            # Fullscreen composition uses the selected monitor's real pixel
            # dimensions. Injected/test backends may omit get_size and then use
            # the configured reference canvas.
            if self.config.fullscreen and callable(getattr(display, "get_size", None)):
                width, height = display.get_size()
            else:
                width, height = self.config.width, self.config.height
            if min(width, height) <= 0:
                raise ValueError("Display returned invalid render dimensions")
            self._render_size = (int(width), int(height))
            scale = min(width / self.config.width, height / self.config.height)
            font_size = max(1, round(self.config.font_size * scale))
            margin = max(1, round(80 * scale))
            edge = max(1, round(12 * scale))
            line_gap = max(1, round(6 * scale))
            icon_size = max(1, round(56 * scale))
            icon_edge = max(1, round(8 * scale))
            font = ImageFont.truetype(self.config.font, font_size)

            def open_expression(name):
                path = self._catalog["expressions"].get(name)
                if path is None:
                    raise CapabilityError(Code.UNSUPPORTED, f"Unknown expression: {name}")
                cap = cv2.VideoCapture(str(path))
                ok, frame = cap.read()
                if not ok:
                    cap.release()
                    raise CapabilityError(Code.DEVICE_ERROR, f"Cannot decode expression: {path}")
                fps = cap.get(cv2.CAP_PROP_FPS)
                return cap, frame, fps if fps > 0 else 25

            capture, background, fps = open_expression(self.config.default_expression)
            self._expression = self.config.default_expression
            next_frame = time.monotonic() + 1 / fps
            while not self._stop.is_set():
                now = time.monotonic()
                if now >= next_frame:
                    ok, frame = capture.read()
                    if not ok:
                        capture.set(cv2.CAP_PROP_POS_FRAMES, 0)
                        ok, frame = capture.read()
                    if not ok:
                        raise OSError("Expression video decoding failed")
                    background = frame; next_frame = now + 1 / fps
                try:
                    operation, args, pending = self._commands.get_nowait()
                except queue.Empty:
                    operation = None
                if operation and not pending.set_running_or_notify_cancel():
                    pending = None; operation = None
                if operation:
                    try:
                        if operation == "expression":
                            name, = args
                            if name != self._expression:
                                new_cap, frame, new_fps = open_expression(name)
                                capture.release(); capture, background, fps = new_cap, frame, new_fps
                                self._expression = name; next_frame = now + 1 / fps
                        elif operation == "text":
                            region, text, duration, alignment = args
                            lines = self._layout(text, font, width, height, margin, line_gap) if text else []
                            self._texts[region] = (lines, duration, None, alignment)
                        elif operation == "clear_text":
                            region, = args
                            if region == "all":
                                self._texts.clear()
                            else:
                                self._texts.pop(region, None)
                        elif operation == "icon":
                            position, name = args
                            if not name:
                                self._icons.pop(position, None)
                            else:
                                path = self._catalog["icons"].get(name)
                                if path is None:
                                    raise CapabilityError(Code.UNSUPPORTED, f"Unknown icon: {name}")
                                with Image.open(path) as icon:
                                    self._icons[position] = icon.convert("RGBA").resize((icon_size, icon_size))
                    except Exception as exc:
                        pending.set_exception(exc); pending = None
                image = Image.fromarray(cv2.cvtColor(cv2.resize(background, (width, height)), cv2.COLOR_BGR2RGB)).convert("RGBA")
                draw = ImageDraw.Draw(image)
                for region, (lines, duration, expiry, alignment) in tuple(self._texts.items()):
                    if expiry is not None and now >= expiry:
                        self._texts.pop(region); continue
                    y = edge if region == "top" else height - edge - len(lines) * (font_size + line_gap)
                    for line in lines:
                        line_width = font.getlength(line)
                        x = (width - line_width) / 2 if alignment == "center" else \
                            width - margin - line_width if alignment == "right" else margin
                        draw.text((max(0, x), y), line, font=font, fill="white",
                                  stroke_width=max(1, round(scale)), stroke_fill="black")
                        y += font_size + line_gap
                for position, icon in self._icons.items():
                    image.alpha_composite(icon, (icon_edge if position == "top_left" else width - icon_edge - icon_size, icon_edge))
                display.present(cv2.cvtColor(__import__('numpy').asarray(image.convert("RGB")), cv2.COLOR_RGB2BGR))
                presented = time.monotonic()
                for region, (lines, duration, expiry, alignment) in tuple(self._texts.items()):
                    if expiry is None:
                        self._texts[region] = (lines, duration,
                                               presented + duration if duration else float("inf"), alignment)
                if not ready.done():
                    self.state = "READY"; ready.set_result(None)
                if pending:
                    pending.set_result(Result()); pending = None
                self._stop.wait(.02)
        except Exception as exc:
            self.state, self.last_error = "ERROR", str(exc)
            if not ready.done():
                ready.set_exception(exc)
            if pending:
                pending.set_exception(exc)
        finally:
            if capture is not None:
                capture.release()
            if display is not None:
                try:
                    display.close()
                except Exception as exc:
                    self._close_error = exc
            while True:
                try:
                    _, _, future = self._commands.get_nowait()
                    if not future.done():
                        future.set_exception(CapabilityError(Code.NOT_READY, "Screen stopped"))
                except queue.Empty:
                    break

    def get_status(self):
        return dict(ready=self.state == "READY", expression=self._expression,
                    render_size=self._render_size, backend=self._active_backend,
                    last_error=self.last_error)

    def get_capabilities(self):
        return dict(expressions=list(self._catalog["expressions"]), text_regions=["top", "bottom"],
                    icons=list(self._catalog["icons"]), icon_positions=["top_left", "top_right"])

    def close(self):
        self._stop.set()
        if self._thread:
            self._thread.join(self.config.request_timeout)
            if self._thread.is_alive():
                raise CapabilityError(Code.TIMEOUT, "GUI worker still alive; display lock retained")
        if self._close_error:
            raise CapabilityError(Code.DEVICE_ERROR, f"Display close failed; lock retained: {self._close_error}")
        self._device_lock.release()
        self.state = "STOPPED"

    stop = close
