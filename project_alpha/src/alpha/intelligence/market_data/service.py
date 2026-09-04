"""Market data service.

Orchestrates data ingestion from a :class:`MarketDataProvider` through
validation, caching, and event publishing.
"""

from __future__ import annotations

import datetime

from alpha.common.events import BaseEvent
from alpha.infrastructure.config.models import AlphaConfig
from alpha.infrastructure.logging.app_logger import get_logger
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.intelligence.market_data.cache import MarketDataCache
from alpha.intelligence.market_data.exceptions import (
    InstrumentNotFoundError,
    InvalidMarketDataError,
)
from alpha.intelligence.market_data.models import Candle, CandleInterval, Quote
from alpha.intelligence.market_data.provider import HistoricalCandleRequest, MarketDataProvider
from alpha.intelligence.market_data.session import MarketSession

logger = get_logger(__name__)


class MarketDataEvent(BaseEvent):
    """Published by :class:`MarketDataService` when new market data arrives."""

    event_type: str = "market_data"

    instrument: str
    data_type: str  # "candle", "quote", "tick", "snapshot"
    payload: dict  # serialised model dict


class MarketDataService:
    """High-level market data service.

    Typical usage::

        provider = CsvMarketDataProvider("data/nifty.csv")
        service = MarketDataService(provider, cache, session, event_bus, config)

        candles = await service.get_historical("NIFTY", TimeFrame.D1, from_dt, to_dt)
        # → service validates, caches, publishes MarketDataEvent, returns candles
    """

    def __init__(
        self,
        provider: MarketDataProvider,
        cache: MarketDataCache,
        session: MarketSession,
        event_bus: EventBus,
        config: AlphaConfig,
        run_id: str | None = None,
        request_id: str | None = None,
    ) -> None:
        self._provider = provider
        self._cache = cache
        self._session = session
        self._event_bus = event_bus
        self._config = config
        self._run_id = run_id
        self._request_id = request_id

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def get_historical(
        self,
        instrument: str,
        interval: CandleInterval,
        from_date: datetime.datetime,
        to_date: datetime.datetime,
    ) -> list[Candle]:
        """Fetch historical candles, validate, cache, and publish."""
        request = HistoricalCandleRequest(
            instrument=instrument,
            interval=interval,
            from_date=from_date,
            to_date=to_date,
        )
        logger.info(
            "Fetching historical candles",
            instrument=instrument,
            interval=interval.value,
            from_date=from_date.isoformat(),
            to_date=to_date.isoformat(),
            request_id=self._request_id,
            run_id=self._run_id,
        )

        candles = await self._provider.get_historical_candles(request)
        self._validate_candles(candles, instrument, interval)

        for candle in candles:
            self._cache.update_candle(candle)
            self._publish_data_event("candle", candle_to_dict(candle))

        logger.info(
            "Historical candles cached and published",
            instrument=instrument,
            count=len(candles),
            request_id=self._request_id,
            run_id=self._run_id,
        )
        return candles

    async def get_quote(self, instrument: str, exchange: str = "NSE") -> Quote | None:
        """Fetch latest quote, cache it, and publish."""
        logger.info(
            "Fetching latest quote",
            instrument=instrument,
            request_id=self._request_id,
            run_id=self._run_id,
        )

        quote = await self._provider.get_latest_quote(instrument, exchange)
        if quote is None:
            logger.warning(
                "No quote returned from provider",
                instrument=instrument,
                request_id=self._request_id,
            )
            return None

        self._validate_quote(quote)
        self._cache.update_quote(quote)
        self._publish_data_event("quote", quote.model_dump())

        logger.info(
            "Quote cached and published",
            instrument=instrument,
            bid=quote.bid_price,
            ask=quote.ask_price,
            request_id=self._request_id,
            run_id=self._run_id,
        )
        return quote

    async def health_check(self) -> bool:
        """Delegate to the underlying provider health check."""
        healthy = await self._provider.health_check()
        logger.info(
            "Market data provider health check",
            healthy=healthy,
            request_id=self._request_id,
        )
        return healthy

    @property
    def cache(self) -> MarketDataCache:
        """Expose the cache for direct read access by downstream services."""
        return self._cache

    @property
    def session(self) -> MarketSession:
        """Expose the session utility."""
        return self._session

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _validate_candles(self, candles: list[Candle], instrument: str, interval: CandleInterval) -> None:
        if not candles:
            raise InstrumentNotFoundError(f"No candles returned for {instrument} ({interval.value})")

        seen = set()
        for c in candles:
            key = (c.timestamp,)
            if key in seen:
                raise InvalidMarketDataError(f"Duplicate candle timestamp {c.timestamp} for {instrument}")
            seen.add(key)

            if c.low > c.high:
                raise InvalidMarketDataError(
                    f"Candle low ({c.low}) > high ({c.high}) for {instrument} at {c.timestamp}"
                )
            if c.open < 0 or c.close < 0:
                raise InvalidMarketDataError(f"Negative price in candle for {instrument} at {c.timestamp}")

    def _validate_quote(self, quote: Quote) -> None:
        if quote.bid_price < 0 or quote.ask_price < 0:
            raise InvalidMarketDataError(f"Negative price in quote for {quote.instrument}")
        if quote.bid_price > quote.ask_price:
            raise InvalidMarketDataError(
                f"Bid ({quote.bid_price}) > ask ({quote.ask_price}) for {quote.instrument}"
            )

    def _publish_data_event(self, data_type: str, payload: dict) -> None:
        event = MarketDataEvent(
            run_id=self._run_id or "",
            request_id=self._request_id or "",
            instrument=payload.get("instrument", ""),
            data_type=data_type,
            payload=payload,
        )
        self._event_bus.publish(event)


def candle_to_dict(candle: Candle) -> dict:
    """Convert a Candle to a serialisable dict with ISO timestamps."""
    d = candle.model_dump()
    d["timestamp"] = candle.timestamp.isoformat() if candle.timestamp else None
    d["close_timestamp"] = candle.close_timestamp.isoformat() if candle.close_timestamp else None
    return d
