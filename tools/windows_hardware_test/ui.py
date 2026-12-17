from __future__ import annotations

from datetime import datetime
from pathlib import Path
import html
import logging
import math
import sys
import threading
import time
import wave

import numpy as np
from PySide6.QtCore import QEvent, QObject, QRunnable, QThreadPool, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QImage, QKeyEvent, QKeySequence, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFileDialog, QFormLayout, QGridLayout,
    QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox,
    QPlainTextEdit, QPushButton, QSpinBox, QDoubleSpinBox, QTabWidget,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .config import AppConfig, Joint, application_dir, available_profiles, load_config
from .report import ITEMS, save_report
from .servo_backend import ServoTester, serial_ports


class JobSignals(QObject):
    success = Signal(object)
    error = Signal(str)
    finished = Signal()


class Job(QRunnable):
    def __init__(self, function):
        super().__init__()
        self.function = function
        self.signals = JobSignals()

    def run(self):
        try:
            self.signals.success.emit(self.function())
        except Exception as exc:
            logging.exception("Background hardware test failed")
            self.signals.error.emit(f"{type(exc).__name__}: {exc}")
        finally:
            self.signals.finished.emit()


class CameraSignals(QObject):
    opened = Signal(int, str)
    frame = Signal(int, object, float, int)
    error = Signal(int, str)
    stopped = Signal(int)


class CameraWorker:
    """Open and read a camera outside the Qt GUI thread.

    Some Windows camera drivers can block for several seconds (or forever) while
    opening a non-existent index.  A daemon thread keeps that driver behaviour
    from freezing the test application or preventing it from closing.
    """

    def __init__(self, token: int, index: int, config: AppConfig):
        self.token = token
        self.index = index
        self.config = config
        self.signals = CameraSignals()
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._run, name=f"camera-{index}-{token}", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()

    def _run(self) -> None:
        cap = None
        try:
            import cv2

            backends = []
            if sys.platform == "win32" and hasattr(cv2, "CAP_DSHOW"):
                backends.append(("DirectShow", cv2.CAP_DSHOW))
            if sys.platform == "win32" and hasattr(cv2, "CAP_MSMF"):
                backends.append(("Media Foundation", cv2.CAP_MSMF))
            backends.append(("Auto", cv2.CAP_ANY))

            backend_name = ""
            for name, backend in backends:
                if self.stop_event.is_set():
                    return
                candidate = cv2.VideoCapture(self.index, backend)
                if candidate.isOpened():
                    cap, backend_name = candidate, name
                    break
                candidate.release()
            if cap is None:
                raise RuntimeError(f"无法打开摄像机 {self.index}，请更换编号或检查设备占用")

            cfg = self.config
            cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*cfg.camera_fourcc))
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, cfg.camera_width)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, cfg.camera_height)
            cap.set(cv2.CAP_PROP_FPS, cfg.camera_fps)
            self.signals.opened.emit(self.token, backend_name)

            frames = 0
            started = time.monotonic()
            consecutive_failures = 0
            while not self.stop_event.is_set():
                ok, image = cap.read()
                if not ok or image is None:
                    consecutive_failures += 1
                    if consecutive_failures >= 20:
                        raise RuntimeError("摄像机已打开，但连续读取不到图像")
                    time.sleep(.03)
                    continue
                consecutive_failures = 0
                frames += 1
                elapsed = max(.001, time.monotonic() - started)
                # Copy before emitting; OpenCV may reuse its receive buffer.
                self.signals.frame.emit(self.token, image.copy(), frames / elapsed, frames)
        except Exception as exc:
            self.signals.error.emit(self.token, f"{type(exc).__name__}: {exc}")
        finally:
            if cap is not None:
                try:
                    cap.release()
                except Exception:
                    pass
            self.signals.stopped.emit(self.token)


def add_result_buttons(layout, window: "MainWindow", item: str, notes):
    row = QHBoxLayout()
    row.addStretch(1)
    passed = QPushButton("人工确认：通过")
    failed = QPushButton("人工确认：失败")
    passed.clicked.connect(lambda: window.mark_result(item, "通过", notes()))
    failed.clicked.connect(lambda: window.mark_result(item, "失败", notes()))
    row.addWidget(passed); row.addWidget(failed)
    layout.addLayout(row)


class CameraPage(QWidget):
    def __init__(self, window: "MainWindow"):
        super().__init__(); self.window = window
        self.worker = None; self.worker_token = 0; self.last_error = ""
        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        self.index = QSpinBox(); self.index.setRange(0, 32)
        self.open_button = QPushButton("打开摄像机")
        self.stop_button = QPushButton("停止")
        controls.addWidget(QLabel("摄像机编号")); controls.addWidget(self.index)
        controls.addWidget(self.open_button); controls.addWidget(self.stop_button); controls.addStretch(1)
        layout.addLayout(controls)
        self.info = QLabel("尚未打开摄像机")
        self.preview = QLabel("摄像机画面")
        self.preview.setAlignment(Qt.AlignCenter); self.preview.setMinimumSize(640, 420)
        self.preview.setStyleSheet("background:#202020;color:white")
        layout.addWidget(self.info); layout.addWidget(self.preview, 1)
        add_result_buttons(layout, window, "摄像机", lambda: self.info.text())
        self.open_button.clicked.connect(self.open); self.stop_button.clicked.connect(self.stop)

    def apply_config(self, config: AppConfig): self.index.setValue(config.camera_index)

    def open(self):
        self.stop()
        self.last_error = ""
        self.open_button.setEnabled(False)
        self.info.setText(f"正在后台打开摄像机 {self.index.value()}……界面仍可正常关闭")
        self.worker = CameraWorker(self.worker_token, self.index.value(), self.window.config)
        self.worker.signals.opened.connect(self._opened)
        self.worker.signals.frame.connect(self._frame)
        self.worker.signals.error.connect(self._error)
        self.worker.signals.stopped.connect(self._stopped)
        self.worker.start()
        # A broken driver may never return from VideoCapture().  Do not wait for
        # it: declare a timeout and let the daemon worker be abandoned safely.
        token = self.worker_token
        QTimer.singleShot(8000, lambda: self._open_timeout(token))

    def _opened(self, token: int, backend: str):
        if token != self.worker_token: return
        self.open_button.setEnabled(True)
        self.info.setText(f"摄像机 {self.index.value()} 已打开（{backend}）")

    def _frame(self, token: int, frame, fps: float, frames: int):
        if token != self.worker_token: return
        import cv2
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        h, w, channels = rgb.shape
        image = QImage(rgb.data, w, h, channels * w, QImage.Format_RGB888).copy()
        self.preview.setPixmap(QPixmap.fromImage(image).scaled(
            self.preview.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.info.setText(f"设备 {self.index.value()}｜实际画面 {w}×{h}｜平均 {fps:.1f} FPS｜连续帧 {frames}")

    def _error(self, token: int, message: str):
        if token != self.worker_token: return
        self.last_error = message
        self.info.setText("摄像机失败：" + message)
        self.open_button.setEnabled(True)

    def _stopped(self, token: int):
        if token != self.worker_token: return
        self.open_button.setEnabled(True)

    def _open_timeout(self, token: int):
        if token != self.worker_token or self.open_button.isEnabled(): return
        self.last_error = "打开摄像机超过 8 秒，已放弃等待；可选择其他编号"
        self.info.setText(self.last_error)
        self.open_button.setEnabled(True)
        if self.worker: self.worker.stop()

    def stop(self):
        if self.worker is not None:
            self.worker.stop()
        self.worker = None
        self.worker_token += 1
        self.open_button.setEnabled(True)


class AudioPage(QWidget):
    def __init__(self, window: "MainWindow"):
        super().__init__(); self.window = window; self.recording = None; self.record_path = None
        layout = QVBoxLayout(self)
        form = QFormLayout(); self.input = QComboBox(); self.output = QComboBox()
        self.channel = QSpinBox(); self.channel.setRange(1, 32)
        form.addRow("麦克风", self.input); form.addRow("扬声器", self.output); form.addRow("录音通道数", self.channel)
        layout.addLayout(form)
        row = QHBoxLayout(); self.refresh_button = QPushButton("刷新音频设备")
        self.record_button = QPushButton("录制麦克风")
        self.play_button = QPushButton("通过扬声器播放"); self.play_button.setEnabled(False)
        row.addWidget(self.refresh_button); row.addWidget(self.record_button); row.addWidget(self.play_button); row.addStretch(1)
        layout.addLayout(row)
        self.level = QLabel("尚未录音")
        self.log = QPlainTextEdit(); self.log.setReadOnly(True)
        layout.addWidget(self.level); layout.addWidget(self.log, 1)
        add_result_buttons(layout, window, "麦克风", lambda: self.log.toPlainText())
        add_result_buttons(layout, window, "扬声器", lambda: self.log.toPlainText())
        self.refresh_button.clicked.connect(self.refresh); self.record_button.clicked.connect(self.record)
        self.play_button.clicked.connect(self.play); self.refresh()

    def apply_config(self, config: AppConfig): self.channel.setValue(config.audio_channels)

    def refresh(self):
        try:
            import sounddevice as sd
            devices = sd.query_devices(); self.input.clear(); self.output.clear()
            for index, device in enumerate(devices):
                if device["max_input_channels"]:
                    self.input.addItem(f"{index}: {device['name']}（输入{device['max_input_channels']}通道）", index)
                if device["max_output_channels"]:
                    self.output.addItem(f"{index}: {device['name']}（输出{device['max_output_channels']}通道）", index)
            self.log.appendPlainText(f"发现输入设备 {self.input.count()} 个，输出设备 {self.output.count()} 个")
        except Exception as exc: self.log.appendPlainText("枚举失败：" + str(exc))

    def _record(self):
        import sounddevice as sd
        cfg = self.window.config; channels = self.channel.value(); device = self.input.currentData()
        frames = int(cfg.audio_seconds * cfg.audio_rate)
        data = sd.rec(frames, samplerate=cfg.audio_rate, channels=channels, dtype="float32", device=device)
        sd.wait()
        peak = float(np.max(np.abs(data))) if data.size else 0.; rms = float(np.sqrt(np.mean(data ** 2))) if data.size else 0.
        directory = Path(self.window.runtime_dir) / "test_results"; directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"microphone_{datetime.now():%Y%m%d_%H%M%S}.wav"
        pcm = np.clip(data * 32767, -32768, 32767).astype("<i2")
        with wave.open(str(path), "wb") as output:
            output.setnchannels(channels); output.setsampwidth(2); output.setframerate(cfg.audio_rate); output.writeframes(pcm.tobytes())
        return data, path, rms, peak

    def record(self):
        if self.input.currentData() is None: QMessageBox.warning(self, "音频", "未找到麦克风"); return
        self.record_button.setEnabled(False); self.level.setText("正在录音，请现场人员说一句话……")
        job = Job(self._record)
        def success(result):
            self.recording, self.record_path, rms, peak = result
            self.level.setText(f"录音完成｜RMS {rms:.4f}｜峰值 {peak:.4f}")
            self.log.appendPlainText(f"录音成功：{self.record_path}")
            self.play_button.setEnabled(True)
        job.signals.success.connect(success); job.signals.error.connect(lambda x: self.log.appendPlainText("录音失败：" + x))
        job.signals.finished.connect(lambda: self.record_button.setEnabled(True)); self.window.start_job(job)

    def play(self):
        if self.recording is None: return
        device = self.output.currentData(); data = self.recording.copy(); rate = self.window.config.audio_rate
        job = Job(lambda: self._play(data, rate, device))
        job.signals.success.connect(lambda _: self.log.appendPlainText("播放完成，请确认声音是否清楚"))
        job.signals.error.connect(lambda x: self.log.appendPlainText("播放失败：" + x)); self.window.start_job(job)

    @staticmethod
    def _play(data, rate, device):
        import sounddevice as sd
        sd.play(data, samplerate=rate, device=device); sd.wait(); return True


class RobustAudioPage(QWidget):
    """Audio loopback test with real Windows-default-device semantics."""

    DEFAULT_DEVICE = "__windows_default__"

    def __init__(self, window: "MainWindow"):
        super().__init__()
        self.window = window
        self.recording = None
        self.record_path = None
        self.record_rate = None
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.input = QComboBox()
        self.output = QComboBox()
        self.channel = QSpinBox(); self.channel.setRange(1, 32)
        form.addRow("麦克风", self.input)
        form.addRow("扬声器", self.output)
        form.addRow("录音通道数", self.channel)
        layout.addLayout(form)
        row = QHBoxLayout()
        self.refresh_button = QPushButton("刷新音频设备")
        self.record_button = QPushButton("录制麦克风")
        self.play_button = QPushButton("通过扬声器播放")
        self.play_button.setEnabled(False)
        for widget in (self.refresh_button, self.record_button, self.play_button): row.addWidget(widget)
        row.addStretch(1); layout.addLayout(row)
        self.level = QLabel("尚未录音")
        self.log = QPlainTextEdit(); self.log.setReadOnly(True)
        layout.addWidget(self.level); layout.addWidget(self.log, 1)
        add_result_buttons(layout, window, "麦克风", lambda: self.log.toPlainText())
        add_result_buttons(layout, window, "扬声器", lambda: self.log.toPlainText())
        self.refresh_button.clicked.connect(self.refresh)
        self.record_button.clicked.connect(self.record)
        self.play_button.clicked.connect(self.play)
        self.refresh()

    def apply_config(self, config: AppConfig):
        self.channel.setValue(config.audio_channels)

    def refresh(self):
        self.input.clear(); self.output.clear()
        try:
            import sounddevice as sd
            self.input.addItem("Windows 系统默认输入设备", self.DEFAULT_DEVICE)
            self.output.addItem("Windows 系统默认输出设备", self.DEFAULT_DEVICE)
            devices = sd.query_devices()
            for index, device in enumerate(devices):
                if int(device["max_input_channels"]) > 0:
                    self.input.addItem(f"{index}: {device['name']}（输入 {device['max_input_channels']} 通道）", index)
                if int(device["max_output_channels"]) > 0:
                    self.output.addItem(f"{index}: {device['name']}（输出 {device['max_output_channels']} 通道）", index)
            defaults = sd.default.device
            self.log.appendPlainText(
                f"发现输入设备 {self.input.count() - 1} 个、输出设备 {self.output.count() - 1} 个；"
                f"系统默认索引：输入 {defaults[0]}、输出 {defaults[1]}"
            )
        except Exception as exc:
            self.log.appendPlainText(f"枚举音频设备失败：{type(exc).__name__}: {exc}")

    @classmethod
    def _device(cls, combo: QComboBox):
        value = combo.currentData()
        return None if value == cls.DEFAULT_DEVICE else value

    def _record(self):
        import sounddevice as sd
        cfg = self.window.config
        device = self._device(self.input)
        info = sd.query_devices(device, "input")
        channels = min(self.channel.value(), int(info["max_input_channels"]))
        if channels < 1:
            raise RuntimeError("所选设备没有音频输入通道")
        rate = int(cfg.audio_rate)
        try:
            sd.check_input_settings(device=device, channels=channels, dtype="float32", samplerate=rate)
        except Exception:
            rate = int(round(float(info["default_samplerate"])))
            sd.check_input_settings(device=device, channels=channels, dtype="float32", samplerate=rate)
        frames = int(cfg.audio_seconds * rate)
        with sd.InputStream(device=device, samplerate=rate, channels=channels, dtype="float32") as stream:
            data, overflowed = stream.read(frames)
        data = np.asarray(data, dtype=np.float32).copy()
        peak = float(np.max(np.abs(data))) if data.size else 0.0
        rms = float(np.sqrt(np.mean(data ** 2))) if data.size else 0.0
        directory = Path(self.window.runtime_dir) / "test_results"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"microphone_{datetime.now():%Y%m%d_%H%M%S}.wav"
        pcm = np.clip(data * 32767, -32768, 32767).astype("<i2")
        with wave.open(str(path), "wb") as output:
            output.setnchannels(channels)
            output.setsampwidth(2)
            output.setframerate(rate)
            output.writeframes(pcm.tobytes())
        return data, path, rms, peak, rate, str(info["name"]), bool(overflowed)

    def record(self):
        if self.input.count() == 0:
            QMessageBox.warning(self, "音频", "未找到麦克风")
            return
        self.record_button.setEnabled(False)
        self.level.setText("正在录音，请现场人员说一句话……")
        job = Job(self._record)

        def success(result):
            self.recording, self.record_path, rms, peak, self.record_rate, name, overflowed = result
            self.level.setText(f"录音完成｜RMS {rms:.4f}｜峰值 {peak:.4f}")
            message = f"录音成功：{self.record_path}\n实际输入设备：{name}；采样率：{self.record_rate} Hz"
            if overflowed: message += "；警告：录音期间发生缓冲区溢出"
            self.log.appendPlainText(message)
            self.play_button.setEnabled(True)

        job.signals.success.connect(success)
        job.signals.error.connect(lambda x: self.log.appendPlainText("录音失败：" + x))
        job.signals.finished.connect(lambda: self.record_button.setEnabled(True))
        self.window.start_job(job)

    def play(self):
        if self.recording is None: return
        device = self._device(self.output)
        data = self.recording.copy()
        rate = int(self.record_rate)
        self.play_button.setEnabled(False)
        job = Job(lambda: self._play(data, rate, device))
        job.signals.success.connect(lambda info: self.log.appendPlainText(f"播放完成（{info}），请确认声音是否清晰"))
        job.signals.error.connect(lambda x: self.log.appendPlainText("播放失败：" + x))
        job.signals.finished.connect(lambda: self.play_button.setEnabled(True))
        self.window.start_job(job)

    @staticmethod
    def _play(data, rate, device):
        import sounddevice as sd
        info = sd.query_devices(device, "output")
        if int(info["max_output_channels"]) < 1:
            raise RuntimeError("所选设备没有音频输出通道")
        if data.ndim == 1: data = data.reshape(-1, 1)
        mono = np.mean(data, axis=1, keepdims=True, dtype=np.float32)
        try:
            sd.check_output_settings(device=device, channels=1, dtype="float32", samplerate=rate)
        except Exception:
            output_rate = int(round(float(info["default_samplerate"])))
            duration = len(mono) / float(rate)
            new_length = max(1, int(round(duration * output_rate)))
            old_x = np.linspace(0.0, 1.0, len(mono), endpoint=False)
            new_x = np.linspace(0.0, 1.0, new_length, endpoint=False)
            mono = np.interp(new_x, old_x, mono[:, 0]).astype(np.float32).reshape(-1, 1)
            rate = output_rate
            sd.check_output_settings(device=device, channels=1, dtype="float32", samplerate=rate)
        with sd.OutputStream(device=device, samplerate=rate, channels=1, dtype="float32") as stream:
            stream.write(np.ascontiguousarray(mono))
        return f"{info['name']}，{rate} Hz，单声道"


class DisplayPattern(QDialog):
    def __init__(self, screen):
        super().__init__(None, Qt.FramelessWindowHint); self.screen = screen
        self.setWindowTitle("显示屏测试（按Esc关闭）")
        self.setGeometry(screen.geometry())
        self.winId()
        if self.windowHandle(): self.windowHandle().setScreen(screen)
        self.showFullScreen()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape: self.close()
        else: super().keyPressEvent(event)

    def paintEvent(self, _event):
        painter = QPainter(self); w, h = self.width(), self.height()
        colors = [QColor("#ff0000"), QColor("#00ff00"), QColor("#0000ff"), QColor("#ffffff"), QColor("#000000")]
        block = max(1, w // len(colors))
        for i, color in enumerate(colors): painter.fillRect(i * block, 0, block + 1, h, color)
        painter.setPen(QColor("#ffff00")); painter.drawRect(2, 2, w - 5, h - 5)
        painter.setPen(QColor("#00ffff")); painter.drawText(30, 55, f"显示屏测试  {self.screen.name()}  {w}×{h}  按 Esc 关闭")


class DisplayPage(QWidget):
    def __init__(self, window: "MainWindow"):
        super().__init__(); self.window = window; self.pattern = None
        layout = QVBoxLayout(self); self.combo = QComboBox(); self.info = QPlainTextEdit(); self.info.setReadOnly(True)
        row = QHBoxLayout(); self.refresh_button = QPushButton("重新检测显示器")
        self.settings_button = QPushButton("打开Windows显示设置")
        self.test_button = QPushButton("在所选屏幕显示测试画面")
        row.addWidget(self.combo); row.addWidget(self.refresh_button); row.addWidget(self.settings_button); row.addWidget(self.test_button)
        layout.addLayout(row); layout.addWidget(QLabel("如只有一个屏幕，请按 Win+P 并选择“扩展”，然后重新检测。"))
        layout.addWidget(self.info, 1); add_result_buttons(layout, window, "显示屏", lambda: self.info.toPlainText())
        self.refresh_button.clicked.connect(self.refresh); self.settings_button.clicked.connect(self.open_settings)
        self.test_button.clicked.connect(self.show_pattern); self.refresh()

    def refresh(self):
        self.combo.clear(); self.info.clear()
        for index, screen in enumerate(QApplication.screens()):
            geometry = screen.geometry(); self.combo.addItem(f"{index + 1}: {screen.name()} {geometry.width()}×{geometry.height()}", index)
            self.info.appendPlainText(f"显示器{index + 1}：{screen.name()}，{geometry.width()}×{geometry.height()}，位置({geometry.x()},{geometry.y()})")

    def open_settings(self):
        import subprocess
        subprocess.Popen(["cmd", "/c", "start", "", "ms-settings:display"], shell=False)

    def show_pattern(self):
        index = self.combo.currentData()
        if index is None: return
        self.pattern = DisplayPattern(QApplication.screens()[index]); self.pattern.show()


class ServoPage(QWidget):
    def __init__(self, window: "MainWindow"):
        super().__init__(); self.window = window; self.backend = ServoTester(); self.rows = {}
        layout = QVBoxLayout(self)
        connect = QHBoxLayout(); self.port = QComboBox(); self.refresh_button = QPushButton("刷新串口")
        self.connect_button = QPushButton("连接")
        connect.addWidget(QLabel("USB串口")); connect.addWidget(self.port, 1); connect.addWidget(self.refresh_button); connect.addWidget(self.connect_button)
        layout.addLayout(connect)
        safe = QLabel("安全提示：每次只测试一个关节；默认从当前位置小幅移动；请先确认周围无障碍并托稳手臂。")
        safe.setStyleSheet("color:#b00020;font-weight:bold"); layout.addWidget(safe)
        settings = QHBoxLayout(); self.angle = QDoubleSpinBox(); self.angle.setRange(1, 30); self.angle.setSuffix("°")
        self.velocity = QDoubleSpinBox(); self.velocity.setRange(5, 200); self.velocity.setSuffix("°/秒")
        settings.addWidget(QLabel("测试幅度")); settings.addWidget(self.angle); settings.addWidget(QLabel("速度")); settings.addWidget(self.velocity); settings.addStretch(1)
        layout.addLayout(settings)
        self.grid = QGridLayout(); layout.addLayout(self.grid); layout.addStretch(1)
        self.log = QPlainTextEdit(); self.log.setReadOnly(True); self.log.setMaximumHeight(150); layout.addWidget(self.log)
        add_result_buttons(layout, window, "舵机", lambda: self.log.toPlainText())
        self.refresh_button.clicked.connect(self.refresh_ports); self.connect_button.clicked.connect(self.connect_port)
        self.refresh_ports()

    def apply_config(self, config: AppConfig):
        self.angle.setValue(config.test_angle_deg); self.velocity.setValue(config.test_velocity_deg_s)
        while self.grid.count():
            item = self.grid.takeAt(0)
            if item.widget(): item.widget().deleteLater()
        self.rows.clear()
        for column, title in enumerate(("关节", "ID", "状态/角度", "负方向", "正方向", "返回", "释放")):
            self.grid.addWidget(QLabel(f"<b>{title}</b>"), 0, column)
        for row, joint in enumerate(config.joints, 1):
            status = QLabel("未检测"); self.rows[joint.name] = status
            self.grid.addWidget(QLabel(joint.label), row, 0); self.grid.addWidget(QLabel(str(joint.servo_id)), row, 1); self.grid.addWidget(status, row, 2)
            for column, text, action in ((3, "−", -1), (4, "+", 1), (5, "回测试前位置", 0), (6, "释放锁力", 2)):
                button = QPushButton(text); button.clicked.connect(lambda _=False, j=joint, a=action: self.servo_action(j, a)); self.grid.addWidget(button, row, column)

    def refresh_ports(self):
        self.port.clear()
        for item in serial_ports():
            ids = "" if item["vid"] is None else f" VID:{item['vid']:04X} PID:{item['pid']:04X}"
            self.port.addItem(f"{item['device']}｜{item['description']}{ids}", item["device"])

    def connect_port(self):
        port = self.port.currentData()
        if not port: QMessageBox.warning(self, "舵机", "未发现串口"); return
        self.connect_button.setEnabled(False)
        job = Job(lambda: self.backend.connect(port, self.window.config.baudrate))
        def connected(_):
            self.log.appendPlainText(f"已连接 {port}，开始只读检测舵机")
            self.probe_all()
        job.signals.success.connect(connected); job.signals.error.connect(lambda x: self.log.appendPlainText("连接失败：" + x))
        job.signals.finished.connect(lambda: self.connect_button.setEnabled(True)); self.window.start_job(job)

    def probe_all(self):
        joints = self.window.config.joints
        def probe():
            results = []
            for joint in joints:
                try:
                    online = self.backend.ping(joint)
                    angle = self.backend.read_logical_angle(joint) if online else None
                    results.append((joint.name, online, angle, ""))
                except Exception as exc:
                    results.append((joint.name, False, None, str(exc)))
            return results
        job = Job(probe)
        def success(items):
            for name, online, angle, error in items:
                if online and angle is not None:
                    self.rows[name].setText(f"在线 / {angle:.1f}°")
                else:
                    self.rows[name].setText("离线" + (f" / {error}" if error else ""))
        job.signals.success.connect(success); job.signals.error.connect(lambda x: self.log.appendPlainText("检测失败：" + x)); self.window.start_job(job)

    def servo_action(self, joint: Joint, action: int):
        if not self.backend.connected: QMessageBox.warning(self, "舵机", "请先连接串口"); return
        if action in {-1, 1}:
            function = lambda: self.backend.move_relative(joint, action * self.angle.value(), self.velocity.value())
        elif action == 0: function = lambda: (None, self.backend.return_to_start(joint, self.velocity.value()))
        else: function = lambda: self.backend.release(joint)
        job = Job(function)
        def success(result):
            if action in {-1, 0} or action == 1:
                target = result[1] if isinstance(result, tuple) else result
                self.rows[joint.name].setText(f"指令已发送 / 目标 {target:.1f}°")
            else: self.rows[joint.name].setText("已发送释放锁力指令")
            self.log.appendPlainText(f"{joint.label}：{self.rows[joint.name].text()}，请人工观察")
        job.signals.success.connect(success); job.signals.error.connect(lambda x: self.log.appendPlainText(f"{joint.label}失败：{x}")); self.window.start_job(job)

    def close(self): self.backend.close()


class InputPage(QWidget):
    def __init__(self, window: "MainWindow"):
        super().__init__(); self.window = window; self.count = 0; self.last = ""
        layout = QVBoxLayout(self); self.title = QLabel("请按下机器人USB大按钮")
        self.title.setAlignment(Qt.AlignCenter); self.title.setStyleSheet("font-size:26px;font-weight:bold")
        self.detail = QLabel("等待按键事件……"); self.detail.setAlignment(Qt.AlignCenter); self.detail.setStyleSheet("font-size:20px")
        layout.addStretch(1); layout.addWidget(self.title); layout.addWidget(self.detail); layout.addStretch(1)
        add_result_buttons(layout, window, "Input大按钮", lambda: self.detail.text())

    def receive(self, event: QKeyEvent, pressed: bool):
        if event.isAutoRepeat(): return
        name = event.text().strip() or QKeySequence(event.key()).toString() or Qt.Key(event.key()).name.replace("Key_", "")
        if pressed: self.count += 1
        expected = self.window.config.expected_key
        matched = name.lower() in {expected, "return" if expected == "enter" else expected}
        self.last = f"按键：{name}｜{'按下' if pressed else '松开'}｜累计 {self.count} 次｜{'符合预期' if matched else '非预期按键'}"
        self.detail.setText(self.last)


class ReportPage(QWidget):
    def __init__(self, window: "MainWindow"):
        super().__init__(); self.window = window; layout = QVBoxLayout(self)
        form = QFormLayout(); self.operator = QLineEdit(); form.addRow("测试人员", self.operator); layout.addLayout(form)
        self.table = QTableWidget(len(ITEMS), 3); self.table.setHorizontalHeaderLabels(["测试项目", "结果", "备注"])
        for row, name in enumerate(ITEMS):
            self.table.setItem(row, 0, QTableWidgetItem(name)); combo = QComboBox(); combo.addItems(["未测试", "通过", "失败", "跳过"]); self.table.setCellWidget(row, 1, combo); self.table.setItem(row, 2, QTableWidgetItem(""))
        self.table.horizontalHeader().setStretchLastSection(True); layout.addWidget(self.table)
        self.save_button = QPushButton("保存JSON和HTML测试报告"); self.save_button.clicked.connect(self.save); layout.addWidget(self.save_button)

    def mark(self, item: str, result: str, notes: str):
        row = ITEMS.index(item); combo = self.table.cellWidget(row, 1); combo.setCurrentText(result)
        self.table.item(row, 2).setText(notes[-500:])

    def save(self):
        results = {}
        for row, name in enumerate(ITEMS):
            results[name] = {"result": self.table.cellWidget(row, 1).currentText(), "notes": self.table.item(row, 2).text()}
        try:
            json_path, html_path = save_report(self.window.config.profile, self.operator.text(), results)
            QMessageBox.information(self, "报告已保存", f"{json_path}\n{html_path}")
        except Exception as exc: QMessageBox.critical(self, "保存失败", str(exc))


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__(); self.setWindowTitle("小算算机器人Windows硬件检测工具"); self.resize(1060, 760)
        self.pool = QThreadPool.globalInstance(); self._jobs = set(); self.config = load_config(available_profiles()[0])
        self.runtime_dir = application_dir()
        root = QWidget(); layout = QVBoxLayout(root); top = QHBoxLayout()
        self.profile = QComboBox(); self.profile.addItems(available_profiles()); self.profile.setCurrentText(self.config.profile)
        top.addWidget(QLabel("机器人配置")); top.addWidget(self.profile); top.addStretch(1); top.addWidget(QLabel("所有结论均由测试人员人工确认")); layout.addLayout(top)
        self.tabs = QTabWidget(); self.camera = CameraPage(self); self.audio = RobustAudioPage(self); self.display = DisplayPage(self); self.servo = ServoPage(self); self.input = InputPage(self); self.report = ReportPage(self)
        for title, widget in (("摄像机", self.camera), ("麦克风和扬声器", self.audio), ("显示屏", self.display), ("舵机", self.servo), ("Input大按钮", self.input), ("测试报告", self.report)):
            self.tabs.addTab(widget, title)
        layout.addWidget(self.tabs); self.setCentralWidget(root)
        QApplication.instance().installEventFilter(self)
        self.profile.currentTextChanged.connect(self.change_profile); self.apply_config()

    def change_profile(self, profile: str):
        try: self.config = load_config(profile); self.apply_config()
        except Exception as exc: QMessageBox.critical(self, "配置错误", str(exc))

    def apply_config(self):
        self.camera.apply_config(self.config); self.audio.apply_config(self.config); self.servo.apply_config(self.config)

    def mark_result(self, item: str, result: str, notes: str):
        self.report.mark(item, result, notes); self.statusBar().showMessage(f"{item} 已标记为{result}", 4000)

    def start_job(self, job: Job):
        """Keep Python signal objects alive until a worker has really ended."""
        self._jobs.add(job)
        job.signals.finished.connect(lambda j=job: self._jobs.discard(j))
        self.pool.start(job)

    def eventFilter(self, watched, event):
        if event.type() in {QEvent.Type.KeyPress, QEvent.Type.KeyRelease} and isinstance(event, QKeyEvent):
            self.input.receive(event, event.type() == QEvent.Type.KeyPress)
        return super().eventFilter(watched, event)

    def closeEvent(self, event):
        self.camera.stop(); self.servo.close(); super().closeEvent(event)

