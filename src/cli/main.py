import logging
import math
import sys
import traceback

from ..capabilities import CapabilityError
from .context import create_context
from .dispatcher import dispatch
from .errors import CliError, from_capability
from .exit_codes import EXIT_CODES
from .formatter import emit
from .models import CommandResult
from .parser import build_parser


def _validate(args):
    for name in ("timeout", "duration", "speed", "angle", "position"):
        if not hasattr(args, name):
            continue
        value = getattr(args, name)
        if value is not None and (not math.isfinite(value) or name != "position" and value <= 0):
            raise CliError("INVALID_ARGUMENT", f"{name} 必须是正有限数")


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = None
    context = None
    try:
        args = build_parser().parse_args(argv)
        _validate(args)
        logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING,
                            format="%(asctime)s %(levelname)s %(name)s %(message)s")
        context = create_context(args)
        result = dispatch(context)
        emit(result, args.json)
        return 0
    except KeyboardInterrupt:
        result = CommandResult(False, "INTERRUPTED", "用户已中断命令")
        emit(result, bool(args and args.json))
        return EXIT_CODES["INTERRUPTED"]
    except Exception as original:
        exc = from_capability(original) if isinstance(original, CapabilityError) else original
        code = exc.code if isinstance(exc, CliError) else "INVALID_ARGUMENT" if isinstance(exc, ValueError) else "EXECUTION_FAILED"
        emit(CommandResult(False, code, str(exc)), bool(args and args.json))
        if args and args.verbose:
            traceback.print_exc()
        return EXIT_CODES.get(code, 6)
    finally:
        if context is not None:
            try:
                context.close()
            except Exception:
                if args and args.verbose:
                    traceback.print_exc()


if __name__ == "__main__":
    raise SystemExit(main())
