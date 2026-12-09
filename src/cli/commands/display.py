from ..models import CommandResult


def run(ctx):
    args = ctx.args
    if args.display_action == "expression":
        result = ctx.client.set_expression(args.expression, args.duration)
        return CommandResult(message=f"已显示表情：{args.expression}", data=result)
    result = ctx.client.set_text(args.region, args.text, args.duration, args.alignment)
    return CommandResult(message="屏幕文字显示完成", data=result)
