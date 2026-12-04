from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CommandResult:
    ok: bool = True
    code: str = "OK"
    message: str = ""
    data: Any = None
