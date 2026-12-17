from __future__ import annotations

from datetime import datetime
from html import escape
import json
from pathlib import Path


ITEMS = ("摄像机", "麦克风", "扬声器", "显示屏", "舵机", "Input大按钮")


def output_dir() -> Path:
    from .config import application_dir

    path = application_dir() / "test_results"
    path.mkdir(parents=True, exist_ok=True)
    return path


def save_report(profile: str, operator: str, results: dict[str, dict[str, str]]) -> tuple[Path, Path]:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    payload = {
        "tool": "小算算机器人Windows硬件检测工具",
        "time": datetime.now().astimezone().isoformat(timespec="seconds"),
        "profile": profile,
        "operator": operator.strip(),
        "results": results,
    }
    directory = output_dir()
    json_path = directory / f"hardware_test_{stamp}.json"
    html_path = directory / f"hardware_test_{stamp}.html"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    rows = "".join(
        f"<tr><td>{escape(name)}</td><td>{escape(item.get('result', '未测试'))}</td>"
        f"<td>{escape(item.get('notes', ''))}</td></tr>"
        for name, item in results.items()
    )
    html_path.write_text(
        "<!doctype html><html><head><meta charset='utf-8'><title>硬件检测报告</title>"
        "<style>body{font-family:'Microsoft YaHei',sans-serif;margin:32px}"
        "table{border-collapse:collapse;width:100%}th,td{border:1px solid #aaa;padding:8px}"
        "th{background:#eee}</style></head><body>"
        f"<h1>小算算机器人硬件检测报告</h1><p>型号：{escape(profile)}</p>"
        f"<p>测试人员：{escape(operator.strip())}</p><p>时间：{escape(payload['time'])}</p>"
        f"<table><tr><th>项目</th><th>结果</th><th>备注</th></tr>{rows}</table></body></html>",
        encoding="utf-8",
    )
    return json_path, html_path

