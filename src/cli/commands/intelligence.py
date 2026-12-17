import json
from pathlib import Path

import yaml

from ..models import CommandResult


def _put(data, path, value):
    parts = path.split(".")
    if not all(key.isidentifier() for key in parts):
        raise ValueError(f"Invalid configuration key: {path}")
    for key in parts[:-1]:
        data = data.setdefault(key, {})
        if not isinstance(data, dict):
            raise ValueError(f"Conflicting settings: {path}")
    data[parts[-1]] = value


def _options(args):
    values = {}
    try:
        if args.behavior_file:
            values = yaml.safe_load(Path(args.behavior_file).expanduser().read_text(encoding="utf-8-sig"))
            if not isinstance(values, dict):
                raise ValueError("Expected a YAML mapping of behavior settings")
        for setting in args.settings:
            key, sep, raw = setting.partition("=")
            if not sep or not raw.strip():
                raise ValueError("Expected --set KEY=VALUE")
            _put(values, key.strip(), yaml.safe_load(raw))
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"Invalid behavior configuration: {exc}") from exc
    for flag, path in (("greeting", "speech.greetings"), ("gesture", "motion.gesture"),
                       ("expression", "expression.name")):
        value = getattr(args, flag)
        if value is not None:
            if args.behavior != "auto_greet":
                raise ValueError(f"--{flag} is only supported for auto_greet")
            _put(values, path, [value] if flag == "greeting" else value)
    try:
        json.dumps(values, allow_nan=False)
    except (ValueError, TypeError) as exc:
        raise ValueError("Expected JSON-compatible settings") from exc
    return values


def run(ctx):
    operation = ctx.args.operation
    name = getattr(ctx.args, "behavior", "")
    options = {}
    if operation in ("enable", "configure"):
        options = _options(ctx.args)
        if getattr(ctx.args, "reset", False):
            if options or ctx.args.behavior_file:
                raise ValueError("--reset cannot be combined with overrides")
            operation = "reset"
        elif operation == "configure" and not options:
            raise ValueError("Specify --config, --set, a greeting option or --reset")
    data = (ctx.client.intelligence(operation, name, options) if options
            else ctx.client.intelligence(operation, name))
    return CommandResult(message=f"intelligence {operation} {name}".strip(), data=data)
