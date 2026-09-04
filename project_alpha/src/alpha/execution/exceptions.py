from alpha.common.errors import TradingSystemError


class ExecutionError(TradingSystemError):
    """Base exception for all execution failures."""


class OrderValidationError(ExecutionError):
    """Order request failed validation."""


class BrokerConnectionError(ExecutionError):
    """Broker API communication failure."""


class OrderRejectedError(ExecutionError):
    """Order was rejected by the broker."""


class OrderNotFoundError(ExecutionError):
    """Order not found in broker system."""


class BrokerAuthenticationError(ExecutionError):
    """Failed to authenticate with the broker."""


class BrokerApiError(ExecutionError):
    """Broker API returned an error response."""


class SymbolMappingError(ExecutionError):
    """Could not map symbol to broker token."""


class LiveTradingDisabledError(ExecutionError):
    """Live trading is not enabled in configuration."""
