"""Instrument mapping layer between Angel One and Upstox.

Angel One uses numeric token IDs (e.g. ``99926000`` for NIFTY).
Upstox uses instrument keys (e.g. ``NSE_INDEX|Nifty 50`` for NIFTY).

This module provides bidirectional mapping and a unified instrument
resolution API so the strategy never sees broker-specific identifiers.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

# Default mapping for the instruments we actively trade.
# Keys are our canonical symbol names (uppercase).
# Values are (angel_one_token, upstox_instrument_key) tuples.
_DEFAULT_INSTRUMENT_MAP: dict[str, tuple[str, str]] = {
    "NIFTY": ("99926000", "NSE_INDEX|Nifty 50"),
    "BANKNIFTY": ("99926009", "NSE_INDEX|Nifty Bank"),
    "SENSEX": ("99919000", "BSE_INDEX|SENSEX"),
    "INDIAVIX": ("99926017", "NSE_INDEX|India VIX"),
}

# Exchange name mapping: Angel One -> Upstox
_ANGEL_TO_UPSTOX_EXCHANGE: dict[str, str] = {
    "NSE": "NSE",
    "BSE": "BSE",
    "NFO": "NFO",
    "BFO": "BFO",
    "MCX": "MCX",
    "CDS": "CDS",
}

# Upstox interval names (for the historical candle API)
_UPSTOX_INTERVAL_MAP: dict[str, str] = {
    "1m": "1minute",
    "5m": "1minute",    # Upstox v2 doesn't have5m; aggregate from1m
    "15m": "1minute",   # Upstox v2 doesn't have15m; aggregate from1m
    "30m": "30minute",
    "1h": "30minute",   # Upstox v2 doesn't have1h; aggregate from30m
    "1d": "day",
    "1w": "week",
    "1M": "month",
}

# Intervals that Upstox supports natively (no aggregation needed)
_UPSTOX_NATIVE_INTERVALS: set[str] = {"1m", "30m", "1d", "1w", "1M"}

# Intervals that require aggregation from1m candles
_UPSTOX_AGGREGATE_FROM_1M: set[str] = {"5m", "15m"}


class InstrumentMapper:
    """Bidirectional mapper between Angel One tokens and Upstox instrument keys.

    Usage::

        mapper = InstrumentMapper()
        mapper.add("NIFTY", angel_token="99926000", upstox_key="NSE_INDEX|Nifty 50")

        upstox_key = mapper.to_upstox("NIFTY")     # "NSE_INDEX|Nifty 50"
        angel_token = mapper.to_angel("NIFTY")      # "99926000"
        symbol = mapper.from_upstox_key("NSE_INDEX|Nifty 50")  # "NIFTY"
    """

    def __init__(self) -> None:
        self._symbol_to_angel: dict[str, str] = {}
        self._symbol_to_upstox: dict[str, str] = {}
        self._angel_to_symbol: dict[str, str] = {}
        self._upstox_to_symbol: dict[str, str] = {}
        self._load_defaults()

    def _load_defaults(self) -> None:
        for symbol, (angel_token, upstox_key) in _DEFAULT_INSTRUMENT_MAP.items():
            self._symbol_to_angel[symbol] = angel_token
            self._symbol_to_upstox[symbol] = upstox_key
            self._angel_to_symbol[angel_token] = symbol
            self._upstox_to_symbol[upstox_key] = symbol

    def add(
        self,
        symbol: str,
        angel_token: str | None = None,
        upstox_key: str | None = None,
    ) -> None:
        """Register a mapping for a new instrument."""
        sym = symbol.upper()
        if angel_token is not None:
            self._symbol_to_angel[sym] = angel_token
            self._angel_to_symbol[angel_token] = sym
        if upstox_key is not None:
            self._symbol_to_upstox[sym] = upstox_key
            self._upstox_to_symbol[upstox_key] = sym

    def to_upstox(self, symbol: str) -> str | None:
        """Resolve a canonical symbol to an Upstox instrument key."""
        return self._symbol_to_upstox.get(symbol.upper())

    def to_angel(self, symbol: str) -> str | None:
        """Resolve a canonical symbol to an Angel One token."""
        return self._symbol_to_angel.get(symbol.upper())

    def from_upstox_key(self, key: str) -> str | None:
        """Resolve an Upstox instrument key back to a canonical symbol."""
        return self._upstox_to_symbol.get(key)

    def from_angel_token(self, token: str) -> str | None:
        """Resolve an Angel One token back to a canonical symbol."""
        return self._angel_to_symbol.get(token)

    @staticmethod
    def upstox_interval(interval_value: str) -> str:
        """Map a CandleInterval value to Upstox API interval string."""
        return _UPSTOX_INTERVAL_MAP.get(interval_value, "day")

    @staticmethod
    def is_native_interval(interval_value: str) -> bool:
        """True when Upstox supports this interval natively."""
        return interval_value in _UPSTOX_NATIVE_INTERVALS

    @staticmethod
    def needs_aggregation(interval_value: str) -> bool:
        """True when candles must be aggregated from1m data."""
        return interval_value in _UPSTOX_AGGREGATE_FROM_1M

    @staticmethod
    def aggregate_factor(interval_value: str) -> int:
        """Number of1m candles to merge for non-native intervals.

        Returns 1 for native intervals (no aggregation needed).
        """
        factors = {"5m": 5, "15m": 15, "1h": 60}
        return factors.get(interval_value, 1)
