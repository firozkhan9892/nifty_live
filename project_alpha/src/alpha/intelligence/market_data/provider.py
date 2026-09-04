"""Market data provider abstract interface.

Every concrete provider (live broker, CSV backtest file, etc.) must
implement this ABC so that the rest of the system is provider-agnostic.
"""

from __future__ import annotations

import abc
import datetime
from collections.abc import AsyncIterator
from dataclasses import dataclass

from alpha.intelligence.market_data.models import Candle, CandleInterval, Quote, Tick


@dataclass(frozen=True)
class HistoricalCandleRequest:
    """Parameters for requesting historical candles."""

    instrument: str
    interval: CandleInterval
    from_date: datetime.datetime
    to_date: datetime.datetime
    exchange: str = "NSE"

    def __post_init__(self) -> None:
        if self.from_date >= self.to_date:
            raise ValueError("from_date must be before to_date")


class MarketDataProvider(abc.ABC):
    """Abstract base for all market data providers."""

    @abc.abstractmethod
    async def get_historical_candles(self, request: HistoricalCandleRequest) -> list[Candle]:
        """Fetch historical OHLCV candles for the given request."""

    @abc.abstractmethod
    async def get_latest_quote(self, instrument: str, exchange: str = "NSE") -> Quote | None:
        """Fetch the latest quote snapshot for an instrument."""

    @abc.abstractmethod
    async def subscribe_ticks(self, instruments: list[str], exchange: str = "NSE") -> AsyncIterator[Tick]:
        """Subscribe to a live tick stream. Yields Tick objects as they arrive."""

    @abc.abstractmethod
    async def unsubscribe_ticks(self, instruments: list[str], exchange: str = "NSE") -> None:
        """Unsubscribe from a live tick stream."""

    @abc.abstractmethod
    async def health_check(self) -> bool:
        """Return True if the provider is connected and operational."""
