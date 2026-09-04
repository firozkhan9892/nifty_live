from alpha.common.errors import TradingSystemError


class RiskEngineError(TradingSystemError):
    """Base exception for all risk engine failures."""


class RiskLimitExceededError(RiskEngineError):
    """A risk limit was exceeded and the trade was rejected."""


class KillSwitchActiveError(RiskEngineError):
    """Kill switch is active — all trading is halted."""
