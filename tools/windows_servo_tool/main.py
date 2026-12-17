from __future__ import annotations

from pathlib import Path
import faulthandler
import logging
import os
import sys


_FAULT_LOG = None


def _prepare_source_path() -> None:
    if getattr(sys, "frozen", False):
        return
    root = Path(__file__).resolve().parents[2]
    source = root / "src"
    for path in (root, source):
        value = str(path)
        if value not in sys.path:
            sys.path.insert(0, value)


def _configure_diagnostics() -> None:
    global _FAULT_LOG
    base = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
    log_dir = base / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=log_dir / "servo_tool.log",
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(threadName)s %(name)s %(message)s",
        encoding="utf-8",
    )
    _FAULT_LOG = (log_dir / "native_crash.log").open("a", encoding="utf-8")
    faulthandler.enable(_FAULT_LOG, all_threads=True)
    sys.excepthook = lambda kind, value, trace: logging.critical(
        "Unhandled exception", exc_info=(kind, value, trace)
    )


def main() -> int:
    _prepare_source_path()
    _configure_diagnostics()
    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
        from tools.windows_servo_tool.ui import ServoToolWindow
    except Exception as exc:
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, f"程序运行库加载失败：\n{exc}", "小算算舵机工具", 0x10)
        except Exception:
            print(f"程序运行库加载失败：{exc}", file=sys.stderr)
        return 2
    app = QApplication(sys.argv)
    app.setApplicationName("小算算舵机工具")
    try:
        window = ServoToolWindow()
        window.show()
        return app.exec()
    except Exception as exc:
        logging.exception("Servo tool startup failed")
        QMessageBox.critical(None, "启动失败", f"{type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

