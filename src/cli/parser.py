import argparse


def build_parser():
    parser = argparse.ArgumentParser(prog="xiaosuansuan", description="小算算机器人直接能力测试工具")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出最终结果")
    parser.add_argument("--verbose", action="store_true", help="显示调试日志和异常堆栈")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("version", help="显示 CLI 版本")
    sub.add_parser("capabilities", help="读取配置并列出机器人能力")
    status = sub.add_parser("status", help="查看配置或启动单个模块检查状态")
    status.add_argument("module", nargs="?", default="configured",
                        choices=["configured", "audio", "speech", "vision", "display", "motion", "input"])

    say = sub.add_parser("say", help="直接加载 TTS 并播放文字")
    say.add_argument("text")
    say.add_argument("--voice", default="")
    say.add_argument("--speed", type=float, default=1.0)
    say.add_argument("--timeout", type=float, default=120)

    listen = sub.add_parser("listen", help="直接启动 ASR/VAD 并输出识别结果")
    listen.add_argument("--once", action="store_true")
    listen.add_argument("--timeout", type=float)

    see = sub.add_parser("see", help="预览摄像机或保存一帧")
    see.add_argument("--save")
    see.add_argument("--timeout", type=float, default=5)

    display = sub.add_parser("display", help="测试表情屏幕")
    display_sub = display.add_subparsers(dest="display_action", required=True)
    expression = display_sub.add_parser("expression")
    expression.add_argument("expression")
    expression.add_argument("--duration", type=float, default=5)
    text = display_sub.add_parser("text")
    text.add_argument("region", choices=["top", "bottom"])
    text.add_argument("text")
    text.add_argument("--duration", type=float, default=5)
    text.add_argument("--alignment", choices=["left", "center", "right"], default="center")
    expression_alias = sub.add_parser("expression", help="display expression 的兼容别名")
    expression_alias.add_argument("expression")
    expression_alias.add_argument("--duration", type=float, default=5)
    expression_alias.set_defaults(display_action="expression")

    move = sub.add_parser("move", help="测试关节或预设动作")
    move_sub = move.add_subparsers(dest="move_action", required=True)
    move_sub.add_parser("status")
    move_sub.add_parser("reset")
    gesture = move_sub.add_parser("gesture")
    gesture.add_argument("name")
    gesture.add_argument("angle", nargs="?", type=float)
    head = move_sub.add_parser("head")
    head.add_argument("direction", choices=["left", "right", "up", "down"])
    head.add_argument("angle", nargs="?", type=float)
    joint = move_sub.add_parser("joint")
    joint.add_argument("name")
    joint.add_argument("position", type=float, help="绝对目标角度（度）")
    joint.add_argument("--speed", type=float, default=50, help="速度（度/秒）")
    arm = move_sub.add_parser("arm")
    arm.add_argument("parts", nargs="+", metavar="ARG",
                     help="left/right [swing/point] forward/backward/up/down [角度]")
    arm.add_argument("--speed", type=float, default=80, help="速度（度/秒）")

    input_parser = sub.add_parser("input", help="监听物理输入事件")
    input_parser.add_argument("--key")
    input_parser.add_argument("--once", action="store_true")
    input_parser.add_argument("--timeout", type=float)
    return parser
