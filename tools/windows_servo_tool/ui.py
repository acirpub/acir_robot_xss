from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from tools.windows_hardware_test.config import Joint, application_dir, available_profiles, load_config
from tools.windows_hardware_test.servo_backend import ServoTester, serial_ports


class JobSignals(QObject):
    status = Signal(str, str)
    message = Signal(str)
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
            logging.exception("Servo background job failed")
            self.signals.error.emit(f"{type(exc).__name__}: {exc}")
        finally:
            self.signals.finished.emit()


class ServoToolWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("小算算机器人 Windows 舵机测试与零位设置工具")
        self.resize(1080, 760)
        self.pool = QThreadPool.globalInstance()
        self.jobs = set()
        self.backend = ServoTester()
        self.config = load_config(available_profiles()[0])
        self.rows: dict[str, QLabel] = {}
        self.motion_buttons: dict[str, list[QPushButton]] = {}
        self.online: set[str] = set()
        self.released: set[str] = set()
        self.busy = False

        root = QWidget(); layout = QVBoxLayout(root)
        connection = QHBoxLayout()
        self.profile = QComboBox(); self.profile.addItems(available_profiles())
        self.port = QComboBox()
        self.refresh_button = QPushButton("刷新串口")
        self.connect_button = QPushButton("连接并测试")
        connection.addWidget(QLabel("机器人型号")); connection.addWidget(self.profile)
        connection.addWidget(QLabel("USB 串口")); connection.addWidget(self.port, 1)
        connection.addWidget(self.refresh_button); connection.addWidget(self.connect_button)
        layout.addLayout(connection)

        self.tabs = QTabWidget()
        motion_page = QWidget()
        motion_page_layout = QVBoxLayout(motion_page)
        motion_group = QGroupBox("安全运动测试")
        motion_layout = QVBoxLayout(motion_group)
        settings = QHBoxLayout()
        self.angle = QDoubleSpinBox(); self.angle.setRange(1, 30); self.angle.setSuffix("°")
        self.velocity = QDoubleSpinBox(); self.velocity.setRange(5, 200); self.velocity.setSuffix("°/秒")
        settings.addWidget(QLabel("手动步长")); settings.addWidget(self.angle)
        settings.addWidget(QLabel("速度")); settings.addWidget(self.velocity); settings.addStretch(1)
        motion_layout.addLayout(settings)
        self.grid = QGridLayout(); motion_layout.addLayout(self.grid)
        motion_page_layout.addWidget(motion_group)
        motion_page_layout.addStretch(1)

        zero_page = QWidget()
        zero_page_layout = QVBoxLayout(zero_page)
        zero_group = QGroupBox("设置舵机零位（会写入舵机非易失配置）")
        zero_layout = QVBoxLayout(zero_group)
        warning = QLabel(
            "操作顺序：①停止机器人及其他舵机程序；②托稳头部和手臂；③释放全部在线舵机；"
            "④人工摆放零位；⑤确认后逐个写入。设置零位不会自动移动舵机。"
        )
        warning.setWordWrap(True); warning.setStyleSheet("color:#b00020;font-weight:bold")
        zero_layout.addWidget(warning)
        zero_actions = QHBoxLayout()
        self.release_all_button = QPushButton("① 预检并释放全部在线舵机")
        self.safety_check = QCheckBox("已将全部已释放舵机摆放到正确位置")
        zero_actions.addWidget(self.release_all_button); zero_actions.addWidget(self.safety_check, 1)
        zero_layout.addLayout(zero_actions)
        self.set_zero_button = QPushButton("② 将舵机当前位置设置为零点")
        self.set_zero_button.setEnabled(False)
        zero_layout.addWidget(self.set_zero_button)
        zero_page_layout.addWidget(zero_group)
        zero_page_layout.addStretch(1)

        self.tabs.addTab(motion_page, "运动测试")
        self.tabs.addTab(zero_page, "设置零位")
        self.tabs.setCurrentIndex(0)
        layout.addWidget(self.tabs, 1)

        self.log = QPlainTextEdit(); self.log.setReadOnly(True)
        self.log.setMaximumHeight(210)
        layout.addWidget(self.log)
        self.setCentralWidget(root)

        self.refresh_button.clicked.connect(self.refresh_ports)
        self.connect_button.clicked.connect(self.connect_port)
        self.profile.currentTextChanged.connect(self.change_profile)
        self.port.currentIndexChanged.connect(self.reset_connection)
        self.release_all_button.clicked.connect(self.release_all)
        self.safety_check.toggled.connect(self.update_zero_enabled)
        self.set_zero_button.clicked.connect(self.set_all_origins)
        self.refresh_ports(); self.apply_config()

    def start_job(self, job: Job):
        self.jobs.add(job)
        job.signals.finished.connect(lambda j=job: self.jobs.discard(j))
        self.pool.start(job)

    def audit(self, event: str, **fields):
        directory = application_dir() / "test_results"
        directory.mkdir(parents=True, exist_ok=True)
        row = {"time": datetime.now().astimezone().isoformat(), "event": event, **fields}
        with (directory / "windows_servo_tool.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")

    def append(self, text: str):
        self.log.appendPlainText(f"[{datetime.now():%H:%M:%S}] {text}")

    def set_busy(self, value: bool):
        self.busy = value
        for widget in (self.connect_button, self.release_all_button, self.profile, self.port,
                       self.refresh_button, self.angle, self.velocity, self.safety_check):
            widget.setEnabled(not value)
        for name, buttons in self.motion_buttons.items():
            for button in buttons:
                button.setEnabled(not value and name in self.online)
        self.update_zero_enabled()

    def update_zero_enabled(self):
        allowed = not self.busy and bool(self.released) and self.safety_check.isChecked()
        self.set_zero_button.setEnabled(allowed)

    def refresh_ports(self):
        selected = self.port.currentData()
        devices = serial_ports()
        self.port.blockSignals(True)
        self.port.clear()
        for item in devices:
            ids = "" if item["vid"] is None else f" VID:{item['vid']:04X} PID:{item['pid']:04X}"
            self.port.addItem(f"{item['device']}｜{item['description']}{ids}", item["device"])
        if selected is not None:
            index = self.port.findData(selected)
            if index >= 0: self.port.setCurrentIndex(index)
        self.port.blockSignals(False)
        if selected != self.port.currentData():
            self.reset_connection()
        self.append(f"发现 {self.port.count()} 个串口设备")

    def reset_connection(self):
        self.backend.close()
        self.online.clear()
        self.released.clear()
        self.safety_check.setChecked(False)
        for status in self.rows.values():
            status.setText("未检测")
        self.set_busy(False)

    def change_profile(self, profile: str):
        if self.busy: return
        try:
            self.reset_connection()
            self.config = load_config(profile)
            self.apply_config()
            self.append(f"已切换型号：{profile}，请重新连接串口")
        except Exception as exc:
            QMessageBox.critical(self, "配置错误", str(exc))

    def apply_config(self):
        self.angle.setValue(self.config.test_angle_deg)
        self.velocity.setValue(self.config.test_velocity_deg_s)
        while self.grid.count():
            item = self.grid.takeAt(0)
            if item.widget(): item.widget().deleteLater()
        self.rows.clear()
        self.motion_buttons.clear()
        for column, title in enumerate(("关节", "ID", "状态", "负方向", "正方向", "自动测试", "复位")):
            self.grid.addWidget(QLabel(f"<b>{title}</b>"), 0, column)
        for row, joint in enumerate(self.config.joints, 1):
            status = QLabel("未检测"); self.rows[joint.name] = status
            self.grid.addWidget(QLabel(joint.label), row, 0)
            self.grid.addWidget(QLabel(str(joint.servo_id)), row, 1)
            self.grid.addWidget(status, row, 2)
            self.motion_buttons[joint.name] = []
            for column, text, action in ((3, "−", -1), (4, "+", 1), (5, "一键测试", "test"), (6, "回到零位", "zero")):
                button = QPushButton(text)
                button.setEnabled(False)
                self.motion_buttons[joint.name].append(button)
                button.clicked.connect(lambda _=False, j=joint, a=action: self.servo_action(j, a))
                self.grid.addWidget(button, row, column)

    def show_status(self, name: str, status: str):
        self.rows[name].setText(status)

    def connect_port(self):
        port = self.port.currentData()
        if not port:
            QMessageBox.warning(self, "舵机", "未发现串口，请连接 USB 串口后刷新")
            return
        self.reset_connection()
        self.set_busy(True)
        config = self.config
        velocity = self.velocity.value()
        for status in self.rows.values():
            status.setText("检测中")

        def connect_and_home():
            self.backend.connect(port, config.baudrate)
            signals.message.emit(f"已连接 {port}，正在逐个检测配置舵机……")
            online = set()
            for joint in config.joints:
                try:
                    if not self.backend.ping(joint):
                        raise RuntimeError("无响应")
                    self.backend.read_logical_angle(joint)
                    online.add(joint.name)
                    signals.status.emit(joint.name, "在线")
                except Exception as exc:
                    signals.status.emit(joint.name, "离线")
                    signals.message.emit(f"{joint.label} 检测失败：{exc}")

            offline = len(config.joints) - len(online)
            summary = f"舵机检查完成：在线 {len(online)} 个，离线 {offline} 个。"
            if offline:
                signals.message.emit(summary + "已跳过自动回零，请检查接线及舵机 ID。")
                return online
            signals.message.emit(summary + "开始逐个回零。")
            for joint in config.joints:
                signals.status.emit(joint.name, "回零中")
                try:
                    self.backend.move_to(joint, 0.0, velocity)
                except Exception as exc:
                    signals.status.emit(joint.name, "回零失败")
                    signals.message.emit(f"{joint.label} 回零失败，已停止后续自动回零：{exc}")
                    break
                signals.status.emit(joint.name, "在线")
            else:
                signals.message.emit("全部舵机已回到零位。")
            return online

        def connected(online):
            self.online.update(online)
            self.audit("connect_and_home", port=port, profile=config.profile, velocity=velocity,
                       status={name: label.text() for name, label in self.rows.items()})

        def failed(error):
            for status in self.rows.values():
                status.setText("未检测")
            self.append("连接失败：" + error)

        job = Job(connect_and_home)
        signals = job.signals
        signals.status.connect(self.show_status)
        signals.message.connect(self.append)
        signals.success.connect(connected)
        signals.error.connect(failed)
        signals.finished.connect(lambda: self.set_busy(False))
        self.start_job(job)

    def servo_action(self, joint: Joint, action: int | str):
        if self.busy or joint.name not in self.online:
            return
        if not self.backend.connected:
            QMessageBox.warning(self, "舵机", "请先连接串口")
            return
        velocity = self.velocity.value()
        step = self.angle.value()
        if action in (-1, 1):
            function = lambda: self.backend.move_relative(joint, action * step, velocity)
            label = "手动运动"
        elif action == "zero":
            function = lambda: self.backend.move_to(joint, 0.0, velocity)
            label = "回零"
        elif action == "test":
            function = lambda: self.backend.test_directions(joint, velocity)
            label = "一键测试"
        else:
            raise ValueError(f"未知操作：{action}")
        self.set_busy(True)
        self.show_status(joint.name, label + "中")
        if action == "test":
            self.append(f"{joint.label} 0° -> 15° -> 0°（15°位置暂停1秒）")
        job = Job(function)

        def success(result):
            self.show_status(joint.name, "在线")
            if action in (-1, 1):
                current, target = result
                self.append(f"{joint.label} {current:g}° -> {target:g}°，指令已发送")
            elif action == "test":
                self.append(f"{joint.label} 0° -> 15° -> 0° 测试完成")
            else:
                self.append(f"{joint.label} 已发送回到0°指令")
            self.audit("servo_action", joint=joint.name, servo_id=joint.servo_id, action=action, result=str(result))

        def failed(error):
            self.show_status(joint.name, "操作失败")
            self.append(f"{joint.label} {label}失败：{error}")

        job.signals.success.connect(success)
        job.signals.error.connect(failed)
        job.signals.finished.connect(lambda: self.set_busy(False))
        self.start_job(job)

    def release_all(self):
        if not self.backend.connected:
            QMessageBox.warning(self, "设置零位", "请先点击“连接并测试”")
            return
        answer = QMessageBox.warning(
            self,
            "确认释放全部舵机",
            "释放后头部或手臂可能因重力下落。请先托稳所有部件。\n\n确认已托稳并继续释放吗？",
            QMessageBox.Yes | QMessageBox.Cancel,
            QMessageBox.Cancel,
        )
        if answer != QMessageBox.Yes: return
        self.set_busy(True); self.released.clear(); self.safety_check.setChecked(False)
        self.online.clear()
        joints = tuple(self.config.joints)

        def release():
            results = []
            for joint in joints:
                try:
                    angle = self.backend.read_logical_angle(joint)
                    status = self.backend.release(joint)
                    results.append((joint.name, joint.servo_id, angle, status, ""))
                except Exception as exc:
                    results.append((joint.name, joint.servo_id, None, None, str(exc)))
            return results

        job = Job(release)

        def success(results):
            for name, servo_id, angle, status, error in results:
                if error:
                    self.show_status(name, "释放失败")
                    self.append(f"[释放失败] {name}（ID={servo_id}）：{error}")
                    self.audit("release_failed", joint=name, servo_id=servo_id, error=error)
                else:
                    self.show_status(name, "已释放")
                    self.released.add(name)
                    self.append(f"[已释放] {name}（ID={servo_id}），释放前角度 {angle:.1f}°")
                    self.audit("released", joint=name, servo_id=servo_id, angle_deg=angle, result=str(status))
            self.append(f"本次共有 {len(self.released)} 个舵机可设置零位。请人工摆位并勾选摆放确认。")

        job.signals.success.connect(success)
        job.signals.error.connect(lambda error: self.append("释放流程失败：" + error))
        job.signals.finished.connect(lambda: self.set_busy(False))
        self.start_job(job)

    def set_all_origins(self):
        if not self.set_zero_button.isEnabled(): return
        names = set(self.released)
        self.set_busy(True)
        self.append(f"开始将 {len(names)} 个已释放舵机当前位置设置为零点……")
        joints = tuple(joint for joint in self.config.joints if joint.name in names)

        def write_origins():
            results = []
            for joint in joints:
                try:
                    result = self.backend.set_origin(joint)
                    results.append((joint, result, ""))
                except Exception as exc:
                    results.append((joint, None, str(exc)))
            return results

        job = Job(write_origins)

        def success(results):
            for joint, result, error in results:
                if error:
                    self.append(f"[设置失败] {joint.label}（ID={joint.servo_id}）：{error}")
                    self.audit("origin_failed", joint=joint.name, servo_id=joint.servo_id, error=error)
                    continue
                after = result["after_deg"]
                verified = bool(result["zero_verified"])
                if verified:
                    self.append(
                        f"[设置成功] {joint.label}（ID={joint.servo_id}）："
                        f"写入前 {result['before_deg']:.1f}°，写入后 {after:.1f}°"
                    )
                else:
                    self.append(
                        f"[结果待复核] {joint.label}（ID={joint.servo_id}）：指令已发送，"
                        f"但即时反馈为 {after if after is not None else '无'}，请断电重启后复核"
                    )
                self.audit("origin_sent", joint=joint.name, **result)
            self.released.clear(); self.safety_check.setChecked(False)
            self.append("零位流程结束。请断电重启舵机，再进行小幅运动测试确认零位和方向。")

        job.signals.success.connect(success)
        job.signals.error.connect(lambda error: self.append("设置零位流程失败：" + error))
        job.signals.finished.connect(lambda: self.set_busy(False))
        self.start_job(job)

    def closeEvent(self, event):
        try:
            self.backend.close()
        except Exception:
            logging.exception("Failed to close servo port")
        super().closeEvent(event)

