from dataclasses import dataclass

from ..capabilities._support import config_path, config_values
from .errors import CliError


@dataclass(frozen=True)
class CliConfig:
    backend: str
    connect_timeout: float
    command_timeout: float

    @classmethod
    def load(cls, path=None):
        path = path or config_path("cli")
        _, document = config_values(path)
        raw = document.get("cli", document)
        if not isinstance(raw, dict):
            raise CliError("INVALID_ARGUMENT", f"Invalid CLI configuration: {path}")
        backend = str(raw.get("backend", "direct")).strip().lower()
        if backend not in {"direct", "ros2"}:
            raise CliError(
                "INVALID_ARGUMENT",
                f"cli.backend must be 'direct' or 'ros2', got {backend!r}",
            )
        try:
            connect_timeout = float(raw.get("connect_timeout", 3.0))
            command_timeout = float(raw.get("command_timeout", 120.0))
        except (TypeError, ValueError) as exc:
            raise CliError("INVALID_ARGUMENT", "CLI timeouts must be numbers") from exc
        if connect_timeout <= 0 or command_timeout <= 0:
            raise CliError("INVALID_ARGUMENT", "CLI timeouts must be positive")
        return cls(backend, connect_timeout, command_timeout)


def create_client(config=None):
    config = config or CliConfig.load()
    if config.backend == "direct":
        from .direct_client import DirectClient
        return DirectClient()
    from .ros2_client import Ros2Client
    return Ros2Client(config)
