"""Command-line access to the native robot capabilities."""

CLI_VERSION = "0.1.0"


def main(argv=None):
    from .main import main as entry
    return entry(argv)


__all__ = ["CLI_VERSION", "main"]
