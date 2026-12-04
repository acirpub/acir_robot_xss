from ..capabilities import CapabilityError, Code


class CliError(RuntimeError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = str(code)


def from_capability(exc):
    if not isinstance(exc, CapabilityError):
        return exc
    names = {
        Code.INVALID_ARGUMENT: "INVALID_ARGUMENT",
        Code.UNSUPPORTED: "UNSUPPORTED",
        Code.NOT_READY: "NOT_READY",
        Code.BUSY: "BUSY",
        Code.TIMEOUT: "TIMEOUT",
        Code.DEVICE_ERROR: "DEVICE_ERROR",
        Code.CANCELLED: "CANCELLED",
        Code.OUT_OF_RANGE: "OUT_OF_RANGE",
    }
    return CliError(names.get(exc.code, "EXECUTION_FAILED"), str(exc))
