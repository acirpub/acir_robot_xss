from .commands import camera, input as input_command, motion, screen, speech, status


def dispatch(ctx):
    command = ctx.args.command
    if command in {"version", "capabilities", "status"}:
        return status.run(ctx)
    if command in {"say", "listen"}:
        return speech.run(ctx)
    if command == "see":
        return camera.run(ctx)
    if command in {"screen", "expression"}:
        return screen.run(ctx)
    if command == "move":
        return motion.run(ctx)
    if command == "input":
        return input_command.run(ctx)
    raise ValueError(f"Unknown command: {command}")
