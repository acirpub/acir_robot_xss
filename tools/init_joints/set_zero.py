#!/usr/bin/env python3
"""Interactively set every configured FashionStar servo's current pose as zero.

This is a maintenance tool, not a normal Motion capability client.  It opens
the UART exclusively, releases every reachable configured servo, waits for the
operator to place the robot, and only then sends the persistent SET_ORIGIN
command to each released servo.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import struct
import sys
import time
from typing import Callable, Iterable

try:
    from acir_robot_xss.capabilities._support import DeviceLock, config_path
    from acir_robot_xss.capabilities.motion.drivers.servo.bus import resolve_port
    from acir_robot_xss.capabilities.motion.api import MotionConfig
except ModuleNotFoundError as exc:
    # The installed package is named acir_robot_xss, while this repository's
    # intentionally flat source tree is importable as capabilities.  Supporting
    # both keeps this tool useful before editable installation.
    if exc.name != "acir_robot_xss":
        raise
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    from capabilities._support import DeviceLock, config_path
    from capabilities.motion.drivers.servo.bus import resolve_port
    from capabilities.motion.api import MotionConfig


REQUEST_HEADER = b"\x12\x4c"
RESPONSE_HEADER = b"\x05\x1c"
CMD_QUERY_ANGLE = 0x0A
CMD_SET_ORIGIN = 0x17
CMD_STOP = 0x18
STOP_RELEASE = 0x10


@dataclass(frozen=True)
class ServoTarget:
    name: str
    servo_id: int


def packet(command: int, payload: bytes) -> bytes:
    frame = REQUEST_HEADER + bytes((command, len(payload))) + payload
    return frame + bytes((sum(frame) & 0xFF,))


class ServoProtocol:
    """Small request/response boundary for destructive commissioning commands."""

    def __init__(self, uart, timeout: float = 0.6):
        self.uart = uart
        self.timeout = timeout
        self._last_send = float("-inf")

    def request(self, command: int, payload: bytes, servo_id: int) -> bytes | None:
        self.uart.reset_input_buffer()
        frame = packet(command, payload)
        time.sleep(max(0.0, 0.01 - (time.monotonic() - self._last_send)))
        written = self.uart.write(frame)
        if written != len(frame):
            raise OSError(f"串口短写：{written}/{len(frame)} 字节；不会自动重发原点指令")
        self._last_send = time.monotonic()
        self.uart.flush()

        deadline = time.monotonic() + self.timeout
        buffer = bytearray()
        while time.monotonic() < deadline:
            buffer.extend(self.uart.read(64))
            while len(buffer) >= 5:
                if buffer[:2] != RESPONSE_HEADER:
                    del buffer[0]
                    continue
                frame_length = buffer[3] + 5
                if len(buffer) < frame_length:
                    break
                response = bytes(buffer[:frame_length])
                del buffer[:frame_length]
                if (sum(response[:-1]) & 0xFF) != response[-1]:
                    continue
                result = response[4:-1]
                if response[2] == command and result and result[0] == servo_id:
                    return result
        return None

    def read_angle(self, servo_id: int) -> float:
        response = self.request(CMD_QUERY_ANGLE, bytes((servo_id,)), servo_id)
        if response is None or len(response) != 3:
            raise RuntimeError("未收到有效的位置反馈")
        return struct.unpack("<Bh", response)[1] / 10.0

    def release(self, servo_id: int) -> str:
        response = self.request(
            CMD_STOP, struct.pack("<BBH", servo_id, STOP_RELEASE, 0), servo_id
        )
        return response_status(response)

    def set_origin(self, servo_id: int) -> str:
        response = self.request(CMD_SET_ORIGIN, bytes((servo_id, 0)), servo_id)
        return response_status(response)


def response_status(response: bytes | None) -> str:
    if response is None:
        return "sent_unconfirmed"
    if len(response) != 2 or response[1] not in (0, 1):
        raise RuntimeError(f"舵机返回无效响应：{response.hex(' ')}")
    if response[1] == 0:
        raise RuntimeError("舵机明确返回执行失败")
    return "acknowledged"


def configured_targets(config: MotionConfig) -> tuple[ServoTarget, ...]:
    return tuple(ServoTarget(joint.name, joint.servo_id) for joint in config.joints)


def run_workflow(
    protocol: ServoProtocol,
    targets: Iterable[ServoTarget],
    *,
    prompt: Callable[[str], str] = input,
    emit: Callable[..., None] = print,
    audit: Callable[..., None] | None = None,
) -> int:
    """Release all reachable targets, wait for Enter, then set each origin."""
    audit = audit or (lambda *_args, **_kwargs: None)
    released: list[ServoTarget] = []
    failures = 0

    emit("正在检查并释放全部已配置舵机，请托稳头部和手臂……", flush=True)
    for target in targets:
        try:
            angle = protocol.read_angle(target.servo_id)
            status = protocol.release(target.servo_id)
            released.append(target)
            audit("released", target, angle_deg=angle, status=status)
            suffix = "已确认" if status == "acknowledged" else "指令已发送，舵机未返回确认"
            emit(
                f"[已释放] {target.name}（ID={target.servo_id}），"
                f"当前角度 {angle:.1f}°，{suffix}",
                flush=True,
            )
        except Exception as exc:
            failures += 1
            audit("release_failed", target, error=str(exc))
            emit(f"[释放失败] {target.name}（ID={target.servo_id}）：{exc}", flush=True)

    if not released:
        emit("没有可安全校准的舵机，未发送任何设置原点指令。", file=sys.stderr)
        return 1

    emit("\n全部可用舵机已执行释放锁力。")
    emit("请用手将头部、左右手臂及指向关节摆放到期望的零位。")
    emit("确认机器人已被可靠支撑，避免松手后部件跌落或碰撞机身。")
    try:
        prompt("摆放完成后按回车键写入舵机原点；按 Ctrl+C 取消：")
    except (EOFError, KeyboardInterrupt):
        emit("\n操作已取消；舵机保持释放状态，未写入任何原点。")
        return 130

    emit("\n开始将各舵机当前位置写入为原点……", flush=True)
    for target in released:
        try:
            before = protocol.read_angle(target.servo_id)
            status = protocol.set_origin(target.servo_id)
            time.sleep(0.05)
            verified = False
            after = None
            try:
                after = protocol.read_angle(target.servo_id)
                verified = math.isfinite(after) and abs(after) <= 1.0
            except Exception:
                pass
            audit(
                "origin_sent",
                target,
                before_deg=before,
                after_deg=after,
                status=status,
                zero_verified=verified,
            )
            if verified:
                emit(
                    f"[设置成功] {target.name}（ID={target.servo_id}）："
                    f"原位置 {before:.1f}°，设置后 {after:.1f}°",
                    flush=True,
                )
            elif status == "acknowledged":
                emit(
                    f"[写入已确认] {target.name}（ID={target.servo_id}）："
                    "舵机已确认原点指令，但即时零度反馈未通过，请断电重启后复核",
                    flush=True,
                )
            else:
                failures += 1
                emit(
                    f"[结果待复核] {target.name}（ID={target.servo_id}）："
                    "原点指令已发送但没有响应，不能据此确认持久化成功",
                    flush=True,
                )
        except Exception as exc:
            failures += 1
            audit("origin_failed", target, error=str(exc))
            emit(f"[设置失败] {target.name}（ID={target.servo_id}）：{exc}", flush=True)

    emit("\n设置流程完成。请断电重启舵机，再运行运动测试确认零位和方向。")
    return 0 if failures == 0 else 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="释放当前型号的全部舵机，并将人工摆放位置写为舵机原点"
    )
    parser.add_argument("--config", type=Path, help="覆盖当前型号的 motion YAML 配置")
    parser.add_argument("--timeout", type=float, default=0.6, help="单条响应超时秒数")
    parser.add_argument(
        "--log",
        type=Path,
        default=Path("test_results/servo_zero.jsonl"),
        help="校准审计日志路径",
    )
    parser.add_argument("--dry-run", action="store_true", help="只显示目标和协议帧，不打开串口")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not math.isfinite(args.timeout) or not 0.05 <= args.timeout <= 5.0:
        print("ERROR: --timeout 必须在 0.05 到 5 秒之间", file=sys.stderr)
        return 1

    try:
        motion_path = args.config.resolve() if args.config else config_path("motion")
        config = MotionConfig.from_yaml(motion_path)
        targets = configured_targets(config)
        if not targets:
            raise RuntimeError(f"运动配置没有舵机：{motion_path}")
        port = resolve_port(config)
    except Exception as exc:
        print(f"ERROR: 无法加载舵机配置：{exc}", file=sys.stderr)
        return 1

    print(f"运动配置：{motion_path}")
    print(f"舵机串口：{port}")
    print("目标舵机：" + "、".join(f"{item.name}(ID={item.servo_id})" for item in targets))

    if args.dry_run:
        for target in targets:
            release = packet(
                CMD_STOP, struct.pack("<BBH", target.servo_id, STOP_RELEASE, 0)
            )
            origin = packet(CMD_SET_ORIGIN, bytes((target.servo_id, 0)))
            print(f"{target.name}: release={release.hex(' ')} origin={origin.hex(' ')}")
        return 0

    args.log = args.log.expanduser().resolve()
    args.log.parent.mkdir(parents=True, exist_ok=True)

    def audit(event: str, target: ServoTarget, **fields) -> None:
        row = {
            "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "event": event,
            "joint": target.name,
            "servo_id": target.servo_id,
            "port": port,
            **fields,
        }
        with args.log.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")

    identity = "serial:" + (port.upper() if os.name == "nt" else os.path.realpath(port))
    lock = DeviceLock(identity)
    try:
        lock.acquire()
    except Exception as exc:
        print(
            "ERROR: 舵机串口正在被占用。请先停止机器人、Motion 和其他舵机工具。"
            f"\n详细信息：{exc}",
            file=sys.stderr,
        )
        return 1

    try:
        import serial

        options = {
            "port": port,
            "baudrate": config.baudrate,
            "timeout": 0.02,
            "write_timeout": 1.0,
        }
        if os.name != "nt":
            options["exclusive"] = True
        with serial.Serial(**options) as uart:
            return run_workflow(
                ServoProtocol(uart, args.timeout), targets, audit=audit
            )
    except PermissionError as exc:
        print(f"ERROR: 没有串口访问权限：{exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"ERROR: 零位设置工具运行失败：{exc}", file=sys.stderr)
        return 1
    finally:
        lock.release()


if __name__ == "__main__":
    raise SystemExit(main())
