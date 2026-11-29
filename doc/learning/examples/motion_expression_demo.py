"""肢体动作：列出或执行当前型号支持的预设动作。"""
from __future__ import annotations

import argparse

from acir_robot_xss.capabilities.motion import Motion
from acir_robot_xss.capabilities.motion.gestures import Gestures


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--gesture", default="nod")
    parser.add_argument("--angle", type=float)
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--execute", action="store_true", help="确认现场安全后才执行真机动作")
    args = parser.parse_args()

    with Motion() as motion:
        gestures = Gestures(motion)
        if args.list:
            print("关节：", [item.name for item in motion.get_capabilities()])
            print("动作：", sorted(gestures.available))
            return 0
        if args.gesture not in gestures.available:
            raise SystemExit(f"当前型号不支持 {args.gesture!r}，可用值：{sorted(gestures.available)}")
        if not args.execute:
            print(f"预演：gesture={args.gesture} angle={args.angle}。增加 --execute 才会运动。")
            return 0
        gestures.run(args.gesture, args.angle, bypass_cooldown=True)
        print("动作命令已完成；请结合现场观察和 Motion 日志判断机械效果。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

