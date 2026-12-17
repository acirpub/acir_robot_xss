from .commands import intelligence
from .commands import vision, input as input_command, motion, display, speech, status


def dispatch(ctx):
    command = ctx.args.command
    if command == "person":
        from .commands import person
        return person.run(ctx)
    if command == "intelligence":
        return intelligence.run(ctx)
    if command in {"version", "capabilities", "status"}:
        return status.run(ctx)
    if command in {"say", "listen"}:
        return speech.run(ctx)
    if command == "see":
        return vision.run(ctx)
    if command in {"display", "expression"}:
        return display.run(ctx)
    if command == "move":
        return motion.run(ctx)
    if command == "input":
        return input_command.run(ctx)
    raise ValueError(f"Unknown command: {command}")
