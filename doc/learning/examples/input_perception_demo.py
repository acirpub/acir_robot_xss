"""触摸感知：把 USB 键盘按键标准化为不带业务语义的 InputEvent。"""
from __future__ import annotations

import argparse
import queue
import time

from acir_robot_xss.capabilities.input import Input


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=float, default=30)
    args = parser.parse_args()
    events: queue.Queue = queue.Queue()

    with Input() as input_module:
        subscription = input_module.subscribe_events(events.put)
        print("请按配置中的 Enter、空格、Esc 或 I。")
        deadline = time.monotonic() + args.seconds
        try:
            while time.monotonic() < deadline:
                try:
                    event = events.get(timeout=0.5)
                except queue.Empty:
                    continue
                print(
                    f"input_id={event.input_id} type={event.event_type} "
                    f"key={event.key_code} duration_ms={event.duration_ms}"
                )
        finally:
            subscription.close()
        print("状态：", input_module.get_status())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

