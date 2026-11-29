"""语音表达：启动 TTS，等待任务完成，并演示 Ctrl+C 取消。"""
from __future__ import annotations

import argparse

from acir_robot_xss.capabilities.voice import Voice


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("text", nargs="?", default="您好，我是小算算。")
    parser.add_argument("--voice", help="音色编号；省略时使用配置中的默认音色")
    parser.add_argument("--speed", type=float, default=1.0)
    args = parser.parse_args()

    with Voice() as voice:
        capabilities = voice.get_capabilities()
        print(f"可用音色：{', '.join(capabilities['voices'])}")
        print(f"默认音色：{capabilities['default_voice']}")
        task = voice.speak(args.text, voice=args.voice or "", speed=args.speed)
        try:
            result = task.wait()
        except KeyboardInterrupt:
            task.cancel()
            result = task.wait(5)
        print(f"code={result.code.name} message={result.message!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

