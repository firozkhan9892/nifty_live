"""Tests for the market data service."""

import datetime
from collections.abc import AsyncIterator

import pytest

from alpha.infrastructure.config.models import AlphaConfig
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.intelligence.market_data.cache import MarketDataCache
from alpha.intelligence.market_data.exceptions import (
    InstrumentNotFoundError,
    InvalidMarketDataError,
)
from alpha.intelligence.market_data.models import Candle, CandleInterval, Quote, Tick
from alpha.intelligence.market_data.provider import HistoricalCandleRequest, MarketDataProvider
from alpha.intelligence.market_data.service import MarketDataEvent, MarketDataService
from alpha.intelligence.market_data.session import MarketSession

# ---------------------------------------------------------------------------
# Mock provider
# ---------------------------------------------------------------------------


class MockProvider(MarketDataProvider):
    def __init__(self) -> None:
        self.candles_to_return: list[Candle] = []
        self.quote_to_return: Quote | None = None
        self.healthy = True
        self.historical_called = False

    async def get_historical_candles(self, request: HistoricalCandleRequest) -> list[Candle]:
        self.historical_called = True
        return self.candles_to_return

    async def get_latest_quote(self, instrument: str, exchange: str = "NSE") -> Quote | None:
        if self.quote_to_return:
            return self.quote_to_return
        return None

    async def subscribe_ticks(self, instruments: list[str], exchange: str = "NSE") -> AsyncIterator[Tick]:
        raise NotImplementedError

    async def unsubscribe_ticks(self, instruments: list[str], exchange: str = "NSE") -> None:
        pass

    async def health_check(self) -> bool:
        return self.healthy


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_provider():
    return MockProvider()


@pytest.fixture
def cache():
    return MarketDataCache(max_history=10)


@pytest.fixture
def session():
    return MarketSession()


@pytest.fixture
def event_bus():
    return EventBus()


@pytest.fixture
def config():
    return AlphaConfig()


@pytest.fixture
def service(mock_provider, cache, session, event_bus, config):
    return MarketDataService(
        provider=mock_provider,
        cache=cache,
        session=session,
        event_bus=event_bus,
        config=config,
        run_id="test-run",
        request_id="test-req",
    )


def _make_candle(
    instrument: str = "NIFTY",
    day: int = 29,
    open_p: float = 19500.0,
    high: float = 19600.0,
    low: float = 19450.0,
    close: float = 19575.5,
    volume: int = 150000,
    is_complete: bool = True,
) -> Candle:
    return Candle(
        instrument=instrument,
        interval=CandleInterval.D1,
        open=open_p,
        high=high,
        low=low,
        close=close,
        volume=volume,
        timestamp=datetime.datetime(2026, 6, day, 5, 0, 0, tzinfo=datetime.timezone.utc),
        is_complete=is_complete,
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestServiceHistorical:
    async def test_get_historical_caches_and_publishes(self, service, mock_provider, cache, event_bus):
        candle = _make_candle()
        mock_provider.candles_to_return = [candle]

        published_events = []
        event_bus.subscribe(MarketDataEvent, lambda e: published_events.append(e))

        result = await service.get_historical(
            instrument="NIFTY",
            interval=CandleInterval.D1,
            from_date=datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc),
            to_date=datetime.datetime(2026, 12, 31, tzinfo=datetime.timezone.utc),
        )

        assert len(result) == 1
        assert result[0].instrument == "NIFTY"

        cached = cache.get_latest_candle("NIFTY", "1d")
        assert cached is not None
        assert cached.close == 19575.5

        assert len(published_events) == 1
        assert published_events[0].data_type == "candle"
        assert published_events[0].instrument == "NIFTY"

    async def test_get_historical_empty_raises(self, service, mock_provider):
        mock_provider.candles_to_return = []
        with pytest.raises(InstrumentNotFoundError):
            await service.get_historical(
                instrument="NIFTY",
                interval=CandleInterval.D1,
                from_date=datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc),
                to_date=datetime.datetime(2026, 12, 31, tzinfo=datetime.timezone.utc),
            )

    async def test_get_historical_validates_low_greater_than_high(self, service, mock_provider):
        candle = _make_candle(low=20000.0, high=19500.0)
        mock_provider.candles_to_return = [candle]
        with pytest.raises(InvalidMarketDataError, match="low.*high"):
            await service.get_historical(
                instrument="NIFTY",
                interval=CandleInterval.D1,
                from_date=datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc),
                to_date=datetime.datetime(2026, 12, 31, tzinfo=datetime.timezone.utc),
            )

    async def test_get_historical_duplicate_timestamps_raises(self, service, mock_provider):
        ts = datetime.datetime(2026, 6, 29, 5, 0, 0, tzinfo=datetime.timezone.utc)
        candle = _make_candle(day=29)
        dup = candle.model_copy(update={"close": 20000.0})
        mock_provider.candles_to_return = [candle, dup]
        with pytest.raises(InvalidMarketDataError, match="Duplicate"):
            await service.get_historical(
                instrument="NIFTY",
                interval=CandleInterval.D1,
                from_date=datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc),
                to_date=datetime.datetime(2026, 12, 31, tzinfo=datetime.timezone.utc),
            )

    async def test_get_historical_caches_all_candles(self, service, mock_provider, cache):
        c1 = _make_candle(day=28)
        c2 = _make_candle(day=29)
        mock_provider.candles_to_return = [c1, c2]
        await service.get_historical(
            instrument="NIFTY",
            interval=CandleInterval.D1,
            from_date=datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc),
            to_date=datetime.datetime(2026, 12, 31, tzinfo=datetime.timezone.utc),
        )
        history = cache.get_candle_history("NIFTY", "1d")
        assert len(history) == 2


class TestServiceQuote:
    async def test_get_quote_caches_and_publishes(self, service, mock_provider, cache, event_bus):
        quote = Quote(
            instrument="NIFTY",
            bid_price=19500.0,
            ask_price=19500.50,
            bid_quantity=100,
            ask_quantity=200,
            timestamp=datetime.datetime(2026, 6, 29, 5, 0, 0, tzinfo=datetime.timezone.utc),
        )
        mock_provider.quote_to_return = quote

        published_events = []
        event_bus.subscribe(MarketDataEvent, lambda e: published_events.append(e))

        result = await service.get_quote("NIFTY")
        assert result is not None
        assert result.bid_price == 19500.0

        cached = cache.get_latest_quote("NIFTY")
        assert cached is not None

        assert len(published_events) == 1
        assert published_events[0].data_type == "quote"

    async def test_get_quote_returns_none_when_provider_returns_none(self, service, mock_provider):
        mock_provider.quote_to_return = None
        result = await service.get_quote("UNKNOWN")
        assert result is None

    async def test_get_quote_validates_bid_above_ask(self, service, mock_provider):
        quote = Quote(
            instrument="NIFTY",
            bid_price=101.0,
            ask_price=100.0,
            bid_quantity=10,
            ask_quantity=10,
            timestamp=datetime.datetime(2026, 6, 29, 5, 0, 0, tzinfo=datetime.timezone.utc),
        )
        mock_provider.quote_to_return = quote
        with pytest.raises(InvalidMarketDataError, match="Bid.*ask"):
            await service.get_quote("NIFTY")


class TestServiceHealth:
    async def test_health_check_healthy(self, service, mock_provider):
        mock_provider.healthy = True
        assert await service.health_check() is True

    async def test_health_check_unhealthy(self, service, mock_provider):
        mock_provider.healthy = False
        assert await service.health_check() is False


class TestServiceProperties:
    def test_cache_property(self, service, cache):
        assert service.cache is cache

    def test_session_property(self, service, session):
        assert service.session is session

    async def test_event_has_run_id(self, service, mock_provider, event_bus):
        candle = _make_candle()
        mock_provider.candles_to_return = [candle]
        published = []
        event_bus.subscribe(MarketDataEvent, lambda e: published.append(e))

        await service.get_historical(
            instrument="NIFTY",
            interval=CandleInterval.D1,
            from_date=datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc),
            to_date=datetime.datetime(2026, 12, 31, tzinfo=datetime.timezone.utc),
        )

        assert len(published) == 1
        assert published[0].run_id == "test-run"
        assert published[0].request_id == "test-req"
