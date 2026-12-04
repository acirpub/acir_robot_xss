import math

from ..models import CommandResult


def run(ctx):
    args = ctx.args
    if args.move_action == "status":
        return CommandResult(message="关节状态", data=ctx.client.joint_status())
    if args.move_action == "reset":
        return CommandResult(message="复位动作已执行", data=ctx.client.gesture("reset", bypass_cooldown=True))
    if args.move_action == "gesture":
        aliases = {"head_nod": "nod", "head_shake": "shake_head",
                   "head_left": "turn_head_left", "head_right": "turn_head_right",
                   "arm_left": "move_left_arm", "arm_right": "move_right_arm"}
        name = aliases.get(args.name, args.name)
        return CommandResult(message=f"动作已执行：{name}",
                             data=ctx.client.gesture(name, args.angle, bypass_cooldown=True))
    if args.move_action == "joint":
        return CommandResult(message=f"关节命令已发送：{args.name}",
                             data=ctx.client.move_joint(args.name, args.position, args.speed))
    if args.move_action == "head":
        names = {"left": "turn_head_left", "right": "turn_head_right",
                 "up": "head_up", "down": "head_down"}
        return CommandResult(message=f"头部动作已执行：{args.direction}",
                             data=ctx.client.gesture(names[args.direction], args.angle, bypass_cooldown=True))
    parts = args.parts
    if len(parts) not in {2, 3, 4} or parts[0] not in {"left", "right"}:
        raise ValueError("用法：move arm left/right [swing/point] forward/backward/up/down [角度]")
    side = parts[0]
    arm_joint = parts[1] if parts[1] in {"swing", "point"} else "swing"
    index = 2 if arm_joint != "swing" or parts[1] == "swing" else 1
    if len(parts) <= index or parts[index] not in {"forward", "backward", "up", "down"}:
        raise ValueError("手臂方向必须是 forward/backward/up/down")
    direction = parts[index]
    if len(parts) > index + 2:
        raise ValueError("手臂命令参数过多")
    angle = float(parts[index + 1]) if len(parts) == index + 2 else 5.0
    if not math.isfinite(angle) or angle <= 0:
        raise ValueError("手臂相对运动角度必须为正数")
    joint = f"{side}_arm_{arm_joint}"
    sign = 1 if direction in {"forward", "up"} else -1
    result, target = ctx.client.move_relative(joint, sign * angle, args.speed)
    return CommandResult(message=f"手臂命令已发送：{joint}",
                         data={"target_deg": target, "result": result})
