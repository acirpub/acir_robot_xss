"""表情表达：播放表情视频并在上下区域显示限时文字。"""
from __future__ import annotations

import argparse
import time

from acir_robot_xss.capabilities.screen import Screen


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--expression", default="happy")
    parser.add_argument("--seconds", type=float, default=5)
    args = parser.parse_args()

    with Screen() as screen:
        available = screen.get_capabilities()["expressions"]
        if args.expression not in available:
            raise SystemExit(f"未知表情 {args.expression!r}，可用值：{available}")
        screen.set_expression(args.expression)
        screen.set_text("top", "正在说话", duration=args.seconds, alignment="center")
        screen.set_text("bottom", "您好，我是小算算。", duration=args.seconds, alignment="center")
        print("屏幕状态：", screen.get_status())
        time.sleep(args.seconds)
        screen.set_expression("neutral")
        screen.set_text("top", "", duration=0)
        screen.set_text("bottom", "", duration=0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

