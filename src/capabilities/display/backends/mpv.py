"""Low-overhead mpv backend for looping expression videos and ASS text OSD."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time
import uuid

from .opencv import monitor_rectangle


class MpvPlayer:
    """Own one mpv process and control it through mpv's JSON IPC socket."""

    def __init__(self, config):
        self.config = config
        self.process = None
        self._socket = None
        self._stream = None
        self._request_id = 0
        self._socket_path = None
        self._rect = None
        self._log = None

    @staticmethod
    def available(executable="mpv"):
        return bool(shutil.which(executable))

    def get_size(self):
        if self._rect is None:
            raise OSError("mpv display is not open")
        return self._rect[2], self._rect[3]

    def open(self, initial_video):
        executable = shutil.which(self.config.player_executable)
        if not executable:
            raise FileNotFoundError(
                f"Display player not found: {self.config.player_executable}; install mpv or select backend: opencv"
            )
        x, y, width, height = monitor_rectangle(
            self.config.monitor_index, self.config.output_name
        )
        self._rect = (x, y, width, height)
        # Keep the Unix socket name short: AF_UNIX paths have a small platform limit.
        self._socket_path = str(Path(tempfile.gettempdir()) / f"xss-mpv-{uuid.uuid4().hex[:12]}.sock")
        geometry = f"{width}x{height}{x:+d}{y:+d}"
        args = [
            executable,
            "--no-config",
            "--idle=yes",
            "--force-window=yes",
            "--keep-open=yes",
            "--loop-file=inf",
            "--no-audio",
            "--hwdec=auto-safe",
            "--input-terminal=no",
            f"--input-ipc-server={self._socket_path}",
            "--terminal=no",
            "--really-quiet",
            "--osc=no",
            "--osd-bar=no",
            "--border=no",
            "--cursor-autohide=always",
            "--auto-window-resize=no",
            "--force-window-position=yes",
            "--keepaspect=no",
            "--keepaspect-window=no",
            f"--geometry={geometry}",
            f"--osd-fonts-dir={Path(self.config.font).parent}",
            f"--osd-font={Path(self.config.font).stem}",
            str(initial_video),
        ]
        self._log = tempfile.TemporaryFile(mode="w+b")
        self.process = subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=self._log,
            # Keep the player in the display node's process group. If a normal
            # close cannot run (for example tmux must force-stop a wedged ROS
            # launch process), the terminal signal then also reaches mpv
            # instead of leaving a fullscreen orphan behind.
            start_new_session=False,
        )
        deadline = time.monotonic() + self.config.request_timeout
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise OSError(
                    f"mpv exited during startup with code {self.process.returncode}: {self.error_summary()}"
                )
            if os.path.exists(self._socket_path):
                try:
                    self._socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    self._socket.settimeout(max(.1, deadline - time.monotonic()))
                    self._socket.connect(self._socket_path)
                    self._stream = self._socket.makefile("rb")
                    # A successful IPC connection is sufficient to prove that
                    # mpv is ready to accept commands.  The media ``path``
                    # property is populated asynchronously and may still be
                    # unavailable for a short time even though the player and
                    # its window are already healthy.  Treating that normal
                    # startup race as a fatal error made the display node exit
                    # intermittently.
                    return
                except (ConnectionRefusedError, FileNotFoundError):
                    if self._socket:
                        self._socket.close()
                    self._socket = None
            time.sleep(.03)
        raise TimeoutError("Timed out waiting for mpv IPC")

    def command(self, *command):
        if not self.alive() or self._socket is None:
            raise OSError("mpv is not running")
        self._request_id += 1
        request_id = self._request_id
        command_value = command[0] if len(command) == 1 and isinstance(command[0], dict) else list(command)
        payload = json.dumps(
            {"command": command_value, "request_id": request_id},
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8") + b"\n"
        self._socket.sendall(payload)
        while True:
            line = self._stream.readline()
            if not line:
                raise OSError("mpv IPC connection closed")
            response = json.loads(line.decode("utf-8"))
            if response.get("request_id") != request_id:
                continue
            error = response.get("error", "success")
            if error != "success":
                raise OSError(f"mpv command failed: {error}; command={command[0]}")
            return response.get("data")

    def load(self, video_path):
        self.command("loadfile", str(video_path), "replace")

    def set_overlay(self, ass_events, width, height):
        # A single overlay contains both text regions, so updates are atomic.
        # Ubuntu 24.04 ships mpv 0.37, whose JSON IPC rejects this command's
        # named-argument map despite advertising the names in input-cmdlist.
        # Its documented positional order is stable for the parameters used.
        self.command("osd-overlay", 1, "ass-events", ass_events, width, height, 0)

    def alive(self):
        return self.process is not None and self.process.poll() is None

    def error_summary(self):
        if self._log is None:
            return "no mpv diagnostics"
        self._log.flush()
        position = self._log.tell()
        self._log.seek(max(0, position - 4096))
        text = self._log.read().decode("utf-8", errors="replace").strip()
        self._log.seek(0, os.SEEK_END)
        return text or "no mpv diagnostics"

    def close(self):
        if self.process is not None and self.process.poll() is None:
            try:
                self.command("quit")
                self.process.wait(timeout=2)
            except Exception:
                self.process.terminate()
                try:
                    self.process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=2)
        if self._stream is not None:
            self._stream.close()
        if self._socket is not None:
            self._socket.close()
        if self._socket_path:
            try:
                os.unlink(self._socket_path)
            except FileNotFoundError:
                pass
        if self._log is not None:
            self._log.close()
            self._log = None
        self.process = self._stream = self._socket = None
