from ..models import CommandResult


def run(ctx):
    args = ctx.args
    if args.command == "say":
        result = ctx.client.say(args.text, args.voice, args.speed, args.timeout)
        return CommandResult(message="语音播放完成", data=result)
    ctx.client.listen(args.once, args.timeout, callback=print)
    return CommandResult(message="语音监听结束")
