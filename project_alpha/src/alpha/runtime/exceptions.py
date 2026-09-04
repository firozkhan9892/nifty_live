class RuntimeError(BaseException):
    """Base exception for all runtime errors."""


class RuntimeConfigError(RuntimeError):
    """Invalid or missing runtime configuration."""


class RuntimeCycleError(RuntimeError):
    """Error during a runtime trading cycle."""


class RuntimeShutdownError(RuntimeError):
    """Error during runtime shutdown."""
