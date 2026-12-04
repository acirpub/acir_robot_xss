"""Source-tree launcher; installed users should run the xiaosuansuan command."""
from pathlib import Path
import sys


def _entry():
    try:
        from acir_robot_xss.cli.main import main
    except ModuleNotFoundError as exc:
        if exc.name != "acir_robot_xss":
            raise
        root = Path(__file__).resolve().parents[1]
        sys.path.insert(0, str(root))
        from src.cli.main import main
    return main()


if __name__ == "__main__":
    raise SystemExit(_entry())
