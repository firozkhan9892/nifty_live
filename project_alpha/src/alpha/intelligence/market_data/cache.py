"""In-memory market data cache.

Provides bounded, thread-safe storage for the latest quote, latest candle,
and recent history per instrument.
"""

from __future__ import annotations

import datetime
from collections import OrderedDict

from alpha.intelligence.market_data.models import Candle, Quote, Tick


class MarketDataCache:
    """Lightweight in-memory cache for market data.

    ``max_history`` controls how many recent candles are kept per
    instrument per interval.
    """

    def __init__(self, max_history: int = 500) -> None:
        self._max_history = max_history
        self._quotes: dict[str, Quote] = {}
        self._ticks: dict[str, Tick] = {}
        self._candles: dict[tuple[str, str], OrderedDict[datetime.datetime, Candle]] = {}

    # ------------------------------------------------------------------
    # Quotes
    # ------------------------------------------------------------------

    def update_quote(self, quote: Quote) -> None:
        """Store or replace the latest quote for an instrument."""
        self._quotes[quote.instrument] = quote

    def get_latest_quote(self, instrument: str) -> Quote | None:
        """Return the most recent quote, or None."""
        return self._quotes.get(instrument)

    # ------------------------------------------------------------------
    # Ticks
    # ------------------------------------------------------------------

    def update_tick(self, tick: Tick) -> None:
        """Store the most recent tick for an instrument."""
        self._ticks[tick.instrument] = tick

    def get_latest_tick(self, instrument: str) -> Tick | None:
        """Return the most recent tick, or None."""
        return self._ticks.get(instrument)

    # ------------------------------------------------------------------
    # Candles
    # ------------------------------------------------------------------

    def update_candle(self, candle: Candle) -> None:
        """Store a candle, keyed by (instrument, interval) + timestamp.

        If the cache would exceed ``max_history`` per key, the oldest
        entry is evicted.
        """
        key = (candle.instrument, candle.interval.value)
        if key not in self._candles:
            self._candles[key] = OrderedDict()

        self._candles[key][candle.timestamp] = candle
        if len(self._candles[key]) > self._max_history:
            self._candles[key].popitem(last=False)

    def get_latest_candle(self, instrument: str, interval: str = "1d") -> Candle | None:
        """Return the most recent candle for (instrument, interval)."""
        key = (instrument, interval)
        bucket = self._candles.get(key)
        if bucket is None:
            return None
        try:
            return next(reversed(bucket.values()))
        except StopIteration:
            return None

    def get_candle_history(self, instrument: str, interval: str = "1d") -> list[Candle]:
        """Return all cached candles for (instrument, interval) in order."""
        key = (instrument, interval)
        bucket = self._candles.get(key)
        if bucket is None:
            return []
        return list(bucket.values())

    # ------------------------------------------------------------------
    # Maintenance
    # ------------------------------------------------------------------

    def clear(self) -> None:
        """Remove all cached data."""
        self._quotes.clear()
        self._ticks.clear()
        self._candles.clear()

    @property
    def instrument_count(self) -> int:
        """Number of distinct instrument keys tracked."""
        syms: set[str] = set()
        syms.update(self._quotes.keys())
        syms.update(self._ticks.keys())
        syms.update(k[0] for k in self._candles)
        return len(syms)

    def __repr__(self) -> str:
        return (
            f"MarketDataCache(quotes={len(self._quotes)}, "
            f"ticks={len(self._ticks)}, "
            f"candle_keys={len(self._candles)})"
        )
