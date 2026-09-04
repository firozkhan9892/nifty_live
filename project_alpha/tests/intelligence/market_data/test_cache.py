"""Tests for the in-memory market data cache."""

import datetime

import pytest

from alpha.intelligence.market_data.cache import MarketDataCache
from alpha.intelligence.market_data.models import Candle, Quote, Tick, TimeFrame


@pytest.fixture
def cache():
    return MarketDataCache(max_history=3)


class TestQuoteCache:
    def test_update_and_get_quote(self, cache):
        q = Quote(
            instrument="NIFTY",
            bid_price=19500.0,
            ask_price=19500.50,
            bid_quantity=100,
            ask_quantity=200,
            timestamp=datetime.datetime(2026, 6, 29, 5, 0, 0, tzinfo=datetime.timezone.utc),
        )
        cache.update_quote(q)
        assert cache.get_latest_quote("NIFTY") == q

    def test_get_missing_quote_returns_none(self, cache):
        assert cache.get_latest_quote("UNKNOWN") is None

    def test_update_overwrites_quote(self, cache):
        q1 = Quote(
            instrument="NIFTY", bid_price=100.0, ask_price=101.0,
            bid_quantity=10, ask_quantity=10,
            timestamp=datetime.datetime(2026, 6, 29, 5, 0, 0, tzinfo=datetime.timezone.utc),
        )
        q2 = Quote(
            instrument="NIFTY", bid_price=200.0, ask_price=201.0,
            bid_quantity=20, ask_quantity=20,
            timestamp=datetime.datetime(2026, 6, 29, 5, 1, 0, tzinfo=datetime.timezone.utc),
        )
        cache.update_quote(q1)
        cache.update_quote(q2)
        assert cache.get_latest_quote("NIFTY").bid_price == 200.0


class TestTickCache:
    def test_update_and_get_tick(self, cache):
        t = Tick(
            instrument="NIFTY",
            price=19500.0,
            quantity=100,
            timestamp=datetime.datetime(2026, 6, 29, 5, 0, 0, tzinfo=datetime.timezone.utc),
        )
        cache.update_tick(t)
        assert cache.get_latest_tick("NIFTY") == t

    def test_get_missing_tick_returns_none(self, cache):
        assert cache.get_latest_tick("UNKNOWN") is None

    def test_update_overwrites_tick(self, cache):
        t1 = Tick(
            instrument="NIFTY", price=100.0, quantity=10,
            timestamp=datetime.datetime(2026, 6, 29, 5, 0, 0, tzinfo=datetime.timezone.utc),
        )
        t2 = Tick(
            instrument="NIFTY", price=200.0, quantity=20,
            timestamp=datetime.datetime(2026, 6, 29, 5, 1, 0, tzinfo=datetime.timezone.utc),
        )
        cache.update_tick(t1)
        cache.update_tick(t2)
        assert cache.get_latest_tick("NIFTY").price == 200.0


class TestCandleCache:
    def test_update_and_get_latest_candle(self, cache):
        c = Candle(
            instrument="NIFTY",
            interval=TimeFrame.D1,
            open=100.0,
            high=110.0,
            low=90.0,
            close=105.0,
            volume=1000,
            timestamp=datetime.datetime(2026, 6, 29, 5, 0, 0, tzinfo=datetime.timezone.utc),
        )
        cache.update_candle(c)
        latest = cache.get_latest_candle("NIFTY", "1d")
        assert latest == c

    def test_get_latest_candle_missing(self, cache):
        assert cache.get_latest_candle("UNKNOWN", "1d") is None

    def test_get_candle_history(self, cache):
        c1 = Candle(
            instrument="NIFTY", interval=TimeFrame.D1,
            open=100.0, high=110.0, low=90.0, close=105.0, volume=1000,
            timestamp=datetime.datetime(2026, 6, 29, 5, 0, 0, tzinfo=datetime.timezone.utc),
        )
        c2 = Candle(
            instrument="NIFTY", interval=TimeFrame.D1,
            open=105.0, high=115.0, low=95.0, close=110.0, volume=2000,
            timestamp=datetime.datetime(2026, 6, 30, 5, 0, 0, tzinfo=datetime.timezone.utc),
        )
        cache.update_candle(c1)
        cache.update_candle(c2)
        history = cache.get_candle_history("NIFTY", "1d")
        assert len(history) == 2
        assert history[0].timestamp.day == 29

    def test_bounded_history(self, cache):
        for i in range(5):
            cache.update_candle(
                Candle(
                    instrument="NIFTY",
                    interval=TimeFrame.D1,
                    open=100.0 + i,
                    high=110.0 + i,
                    low=90.0 + i,
                    close=105.0 + i,
                    volume=1000,
                    timestamp=datetime.datetime(2026, 6, 25 + i, 5, 0, 0, tzinfo=datetime.timezone.utc),
                )
            )
        history = cache.get_candle_history("NIFTY", "1d")
        assert len(history) == 3

    def test_candle_history_empty_for_unknown(self, cache):
        assert cache.get_candle_history("UNKNOWN", "1d") == []

    def test_multiple_intervals_independent(self, cache):
        d1 = Candle(
            instrument="NIFTY", interval=TimeFrame.D1,
            open=100.0, high=110.0, low=90.0, close=105.0, volume=1000,
            timestamp=datetime.datetime(2026, 6, 29, 5, 0, 0, tzinfo=datetime.timezone.utc),
        )
        h1 = Candle(
            instrument="NIFTY", interval=TimeFrame.H1,
            open=101.0, high=111.0, low=91.0, close=106.0, volume=500,
            timestamp=datetime.datetime(2026, 6, 29, 5, 0, 0, tzinfo=datetime.timezone.utc),
        )
        cache.update_candle(d1)
        cache.update_candle(h1)
        assert cache.get_latest_candle("NIFTY", "1d") == d1
        assert cache.get_latest_candle("NIFTY", "1h") == h1


class TestCacheMaintenance:
    def test_clear(self, cache):
        q = Quote(
            instrument="NIFTY", bid_price=100.0, ask_price=101.0,
            bid_quantity=10, ask_quantity=10,
            timestamp=datetime.datetime(2026, 6, 29, 5, 0, 0, tzinfo=datetime.timezone.utc),
        )
        cache.update_quote(q)
        cache.clear()
        assert cache.get_latest_quote("NIFTY") is None

    def test_instrument_count(self, cache):
        assert cache.instrument_count == 0
        cache.update_quote(
            Quote(
                instrument="NIFTY", bid_price=100.0, ask_price=101.0,
                bid_quantity=10, ask_quantity=10,
                timestamp=datetime.datetime(2026, 6, 29, 5, 0, 0, tzinfo=datetime.timezone.utc),
            )
        )
        assert cache.instrument_count == 1

    def test_repr(self, cache):
        r = repr(cache)
        assert "MarketDataCache" in r
        assert "quotes=0" in r
