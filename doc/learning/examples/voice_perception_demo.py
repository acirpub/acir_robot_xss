"""语音感知：订阅非流式 ASR 结果并观察 Voice 状态。"""
from __future__ import annotations

import argparse
import queue
import time

from acir_robot_xss.capabilities.voice import Voice


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=float, default=30, help="监听时长")
    args = parser.parse_args()
    results: queue.Queue = queue.Queue()

    with Voice() as voice:
        subscription = voice.subscribe_asr(results.put)
        print("请说话。当前实现会在一句话结束后给出完整识别结果。")
        deadline = time.monotonic() + args.seconds
        try:
            while time.monotonic() < deadline:
                try:
                    result = results.get(timeout=0.5)
                    print(f"ASR [{result.utterance_id[:8]}] {result.text}")
                except queue.Empty:
                    status = voice.get_status()
                    print(
                        f"状态={status['asr_state']} "
                        f"最近音频年龄={status['last_audio_age']} "
                        f"丢弃块={status['dropped_blocks']}",
                        end="\r",
                    )
        finally:
            subscription.close()
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

