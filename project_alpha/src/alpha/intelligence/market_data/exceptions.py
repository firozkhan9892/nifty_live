"""Market data exception hierarchy.

All exceptions inherit from MarketDataError (which inherits from
alpha.common.errors.DataError for cross-module catch compatibility).
"""

from alpha.common.errors import DataError


class MarketDataError(DataError):
    """Base exception for all market data failures."""


class ProviderConnectionError(MarketDataError):
    """Data provider connection or stream failure."""


class InvalidMarketDataError(MarketDataError):
    """Market data failed validation (missing fields, out of range, stale)."""


class InstrumentNotFoundError(MarketDataError):
    """Requested instrument is not available from the provider or cache."""
