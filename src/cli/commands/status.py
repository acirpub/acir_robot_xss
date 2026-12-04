from ..models import CommandResult
from .. import CLI_VERSION


def run(ctx):
    args = ctx.args
    if args.command == "version":
        return CommandResult(message=f"xiaosuansuan CLI {CLI_VERSION}", data={"cli_version": CLI_VERSION})
    if args.command == "capabilities" or args.module == "configured":
        return CommandResult(message="已读取机器人能力配置", data=ctx.client.capabilities())
    return CommandResult(message=f"{args.module} 状态", data=ctx.client.status(args.module))
