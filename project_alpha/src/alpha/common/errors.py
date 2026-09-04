"""Domain-specific exception hierarchy for Project Alpha.

All custom exceptions inherit from TradingSystemError.
Catch TradingSystemError to handle all known system failures.
"""


class TradingSystemError(Exception):
    """Base exception for all Project Alpha domain errors."""


class ConfigError(TradingSystemError):
    """Configuration loading or validation failed."""


class EventValidationError(TradingSystemError):
    """Event data failed validation against its schema."""


class AuditLogError(TradingSystemError):
    """Audit log write, read, or initialization failed."""


class DataError(TradingSystemError):
    """Data pipeline error (missing data, corruption, feed failure)."""


class SignalError(TradingSystemError):
    """Strategy signal generation or validation failed."""


class RiskLimitBreached(TradingSystemError):
    """A risk limit was exceeded. Trade rejected or position closed."""


class BrokerError(TradingSystemError):
    """Broker API communication failure."""


class ExecutionError(TradingSystemError):
    """Order execution failure (fill, rejection, timeout)."""


class MessagingError(TradingSystemError):
    """Event bus publish/subscribe failure."""


class NotificationError(TradingSystemError):
    """Notification delivery or configuration failure."""


class MonitoringError(TradingSystemError):
    """Monitoring or health check failure."""
