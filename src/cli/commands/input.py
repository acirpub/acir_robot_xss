from ..formatter import primitive
from ..models import CommandResult


def run(ctx):
    args = ctx.args
    ctx.client.input_events(args.key, args.once, args.timeout,
                            callback=lambda event: print(primitive(event)))
    return CommandResult(message="输入监听结束")
