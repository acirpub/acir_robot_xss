"""Manual USB keyboard input monitor; it performs no robot action."""
import argparse
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from capabilities.input import Input, InputConfig  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Print normalized robot input events")
    parser.add_argument("--config", default=str(ROOT / "configs" / "capabilities" / "input" / "N2601.yaml"))
    args = parser.parse_args()
    config = InputConfig.from_yaml(args.config)
    with Input(config) as robot_input:
        subscription = robot_input.subscribe_events(
            lambda event: print(
                f"input={event.input_id} key={event.key_code} "
                f"event={event.event_type} duration_ms={event.duration_ms}",
                flush=True,
            )
        )
        print(robot_input.get_status(), flush=True)
        print("Press configured keys; Ctrl+C exits.", flush=True)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        finally:
            subscription.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
