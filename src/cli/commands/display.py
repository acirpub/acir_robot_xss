from ..models import CommandResult


def run(ctx):
    args = ctx.args
    if args.display_action == "expression":
        result = ctx.client.set_expression(args.expression)
        return CommandResult(message=f"已显示表情：{args.expression}", data=result)
    if args.display_action == "clear":
        result = ctx.client.clear_text(args.region)
        return CommandResult(message=f"屏幕文字已清除：{args.region}", data=result)
    result = ctx.client.set_text(args.region, args.text, args.alignment)
    return CommandResult(message="屏幕文字显示完成", data=result)
