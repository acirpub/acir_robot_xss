"""视觉感知：读取最新 BGR 图像，打印观测参数并可保存一帧。"""
from __future__ import annotations

import argparse
from pathlib import Path
import time

from acir_robot_xss.capabilities.camera import Camera
from acir_robot_xss.capabilities.types import CapabilityError


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=float, default=10)
    parser.add_argument("--snapshot", type=Path, help="保存一帧图像")
    args = parser.parse_args()

    with Camera() as camera:
        deadline = time.monotonic() + args.seconds
        saved = False
        while time.monotonic() < deadline:
            try:
                frame = camera.get_latest_frame()
            except CapabilityError:
                time.sleep(0.1)
                continue
            height, width, channels = frame.image.shape
            print(
                f"seq={frame.sequence} size={width}x{height}x{channels} "
                f"mean={frame.image.mean():.1f} status={camera.get_status()['state']}",
                end="\r",
            )
            if args.snapshot and not saved:
                import cv2

                args.snapshot.parent.mkdir(parents=True, exist_ok=True)
                if not cv2.imwrite(str(args.snapshot), frame.image):
                    raise OSError(f"无法写入图像：{args.snapshot}")
                saved = True
            time.sleep(0.2)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

