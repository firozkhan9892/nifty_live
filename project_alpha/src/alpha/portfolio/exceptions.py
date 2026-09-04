from alpha.common.errors import TradingSystemError


class PortfolioError(TradingSystemError):
    """Base exception for all portfolio failures."""


class PositionError(PortfolioError):
    """Position lifecycle error (invalid operation, reversal, etc.)."""


class PositionSizingError(PortfolioError):
    """Position sizing calculation failed (invalid input, zero risk, etc.)."""
