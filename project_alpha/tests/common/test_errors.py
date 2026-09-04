"""Tests for the domain exception hierarchy."""

from alpha.common.errors import (
    AuditLogError,
    BrokerError,
    ConfigError,
    DataError,
    EventValidationError,
    ExecutionError,
    MessagingError,
    RiskLimitBreached,
    SignalError,
    TradingSystemError,
)


def test_trading_system_error_is_base() -> None:
    """All custom exceptions should inherit from TradingSystemError."""
    assert issubclass(ConfigError, TradingSystemError)
    assert issubclass(EventValidationError, TradingSystemError)
    assert issubclass(AuditLogError, TradingSystemError)
    assert issubclass(DataError, TradingSystemError)
    assert issubclass(SignalError, TradingSystemError)
    assert issubclass(RiskLimitBreached, TradingSystemError)
    assert issubclass(BrokerError, TradingSystemError)
    assert issubclass(ExecutionError, TradingSystemError)
    assert issubclass(MessagingError, TradingSystemError)


def test_exception_accepts_message() -> None:
    """All exceptions should accept and store a message string."""
    msg = "test error message"
    exc = ConfigError(msg)
    assert str(exc) == msg


def test_exception_accepts_cause() -> None:
    """Exceptions should support chaining via 'from'."""
    try:
        raise ValueError("original cause")
    except ValueError as cause:
        try:
            raise DataError("wrapped error") from cause
        except DataError as exc:
            assert exc.__cause__ is cause


def test_risk_limit_breached_accepts_details() -> None:
    """RiskLimitBreached should store limit details."""
    exc = RiskLimitBreached("Max daily loss exceeded: -3.5%")
    assert "3.5%" in str(exc)
