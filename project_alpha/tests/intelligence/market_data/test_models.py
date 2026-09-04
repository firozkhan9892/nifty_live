"""Tests for market data domain models."""

import datetime

import pytest
from pydantic import ValidationError

from alpha.intelligence.market_data.models import (
    Candle,
    CandleInterval,
    Instrument,
    InstrumentType,
    MarketDataSnapshot,
    Quote,
    Tick,
    TimeFrame,
)


class TestTick:
    def test_valid_tick(self):
        tick = Tick(
            instrument="NIFTY",
            price=19500.50,
            quantity=75,
            timestamp=datetime.datetime(2026, 6, 29, 5, 0, 0, tzinfo=datetime.timezone.utc),
        )
        assert tick.instrument == "NIFTY"
        assert tick.price == 19500.50
        assert tick.quantity == 75

    def test_negative_price_raises(self):
        with pytest.raises(ValidationError):
            Tick(
                instrument="NIFTY",
                price=-10.0,
                quantity=75,
                timestamp=datetime.datetime(2026, 6, 29, 5, 0, 0, tzinfo=datetime.timezone.utc),
            )

    def test_zero_quantity_raises(self):
        with pytest.raises(ValidationError):
            Tick(
                instrument="NIFTY",
                price=100.0,
                quantity=0,
                timestamp=datetime.datetime(2026, 6, 29, 5, 0, 0, tzinfo=datetime.timezone.utc),
            )

    def test_tick_id_optional(self):
        tick = Tick(
            instrument="NIFTY",
            price=100.0,
            quantity=1,
            timestamp=datetime.datetime(2026, 6, 29, 5, 0, 0, tzinfo=datetime.timezone.utc),
            tick_id="T12345",
        )
        assert tick.tick_id == "T12345"


class TestQuote:
    @pytest.fixture
    def sample_quote(self):
        return Quote(
            instrument="NIFTY",
            bid_price=19500.0,
            ask_price=19500.50,
            bid_quantity=100,
            ask_quantity=200,
            timestamp=datetime.datetime(2026, 6, 29, 5, 0, 0, tzinfo=datetime.timezone.utc),
        )

    def test_valid_quote(self, sample_quote):
        assert sample_quote.instrument == "NIFTY"

    def test_spread(self, sample_quote):
        assert sample_quote.spread == 0.50

    def test_mid_price(self, sample_quote):
        assert sample_quote.mid_price == 19500.25

    def test_negative_bid_raises(self):
        with pytest.raises(ValidationError):
            Quote(
                instrument="NIFTY",
                bid_price=-1.0,
                ask_price=100.0,
                bid_quantity=10,
                ask_quantity=10,
                timestamp=datetime.datetime(2026, 6, 29, 5, 0, 0, tzinfo=datetime.timezone.utc),
            )

    def test_negative_quantity_raises(self):
        with pytest.raises(ValidationError):
            Quote(
                instrument="NIFTY",
                bid_price=100.0,
                ask_price=101.0,
                bid_quantity=-1,
                ask_quantity=10,
                timestamp=datetime.datetime(2026, 6, 29, 5, 0, 0, tzinfo=datetime.timezone.utc),
            )


class TestCandle:
    @pytest.fixture
    def sample_candle(self):
        return Candle(
            instrument="NIFTY",
            interval=TimeFrame.D1,
            open=19500.0,
            high=19600.0,
            low=19450.0,
            close=19575.50,
            volume=150000,
            timestamp=datetime.datetime(2026, 6, 29, 5, 0, 0, tzinfo=datetime.timezone.utc),
            is_complete=True,
        )

    def test_valid_candle(self, sample_candle):
        assert sample_candle.instrument == "NIFTY"
        assert sample_candle.interval == TimeFrame.D1

    def test_body(self, sample_candle):
        assert sample_candle.body == 75.50

    def test_range(self, sample_candle):
        assert sample_candle.range == 150.0

    def test_is_bullish(self, sample_candle):
        assert sample_candle.is_bullish is True

    def test_bearish_candle(self):
        c = Candle(
            instrument="NIFTY",
            interval=TimeFrame.D1,
            open=19600.0,
            high=19650.0,
            low=19400.0,
            close=19450.0,
            volume=100000,
            timestamp=datetime.datetime(2026, 6, 29, 5, 0, 0, tzinfo=datetime.timezone.utc),
        )
        assert c.is_bullish is False
        assert c.body == 150.0

    def test_negative_price_raises(self):
        with pytest.raises(ValidationError):
            Candle(
                instrument="NIFTY",
                interval=TimeFrame.D1,
                open=-100.0,
                high=100.0,
                low=50.0,
                close=75.0,
                volume=1000,
                timestamp=datetime.datetime(2026, 6, 29, 5, 0, 0, tzinfo=datetime.timezone.utc),
            )

    def test_negative_volume_raises(self):
        with pytest.raises(ValidationError):
            Candle(
                instrument="NIFTY",
                interval=TimeFrame.D1,
                open=100.0,
                high=110.0,
                low=90.0,
                close=105.0,
                volume=-1,
                timestamp=datetime.datetime(2026, 6, 29, 5, 0, 0, tzinfo=datetime.timezone.utc),
            )

    def test_candle_interval_alias(self):
        assert CandleInterval is TimeFrame

    def test_open_interest(self):
        c = Candle(
            instrument="NIFTY",
            interval=TimeFrame.D1,
            open=100.0,
            high=110.0,
            low=90.0,
            close=105.0,
            volume=1000,
            open_interest=50000,
            timestamp=datetime.datetime(2026, 6, 29, 5, 0, 0, tzinfo=datetime.timezone.utc),
        )
        assert c.open_interest == 50000


class TestInstrument:
    def test_valid_instrument(self):
        inst = Instrument(
            symbol="NIFTY",
            name="Nifty 50 Index",
            instrument_type=InstrumentType.INDEX,
            lot_size=50,
            tick_size=0.05,
        )
        assert inst.symbol == "NIFTY"
        assert inst.is_active is True

    def test_option_instrument(self):
        inst = Instrument(
            symbol="NIFTY 26JUN26600 CE",
            name="Nifty 26 Jun 26600 Call",
            instrument_type=InstrumentType.OPTION,
            expiry=datetime.date(2026, 6, 26),
            strike=26600.0,
            option_type="CE",
        )
        assert inst.option_type == "CE"
        assert inst.expiry == datetime.date(2026, 6, 26)

    def test_invalid_option_type_raises(self):
        with pytest.raises(ValidationError):
            Instrument(
                symbol="NIFTY FAKE",
                instrument_type=InstrumentType.OPTION,
                option_type="INVALID",
            )

    def test_future_defaults(self):
        inst = Instrument(symbol="NIFTY FUT", instrument_type=InstrumentType.FUTURE)
        assert inst.lot_size == 1
        assert inst.tick_size == 0.05

    def test_zero_lot_size_raises(self):
        with pytest.raises(ValidationError):
            Instrument(
                symbol="NIFTY",
                lot_size=0,
            )


class TestMarketDataSnapshot:
    @pytest.fixture
    def sample_snapshot(self):
        return MarketDataSnapshot(
            instrument="NIFTY",
            timestamp=datetime.datetime(2026, 6, 29, 5, 30, 0, tzinfo=datetime.timezone.utc),
            daily_open=19500.0,
            daily_high=19600.0,
            daily_low=19450.0,
            daily_volume=150000,
            change=75.50,
            change_pct=0.39,
        )

    def test_valid_snapshot(self, sample_snapshot):
        assert sample_snapshot.instrument == "NIFTY"
        assert sample_snapshot.change_pct == 0.39
        assert sample_snapshot.last_tick is None

    def test_with_tick(self, sample_snapshot):
        tick = Tick(
            instrument="NIFTY",
            price=19550.0,
            quantity=100,
            timestamp=datetime.datetime(2026, 6, 29, 5, 30, 0, tzinfo=datetime.timezone.utc),
        )
        sample_snapshot.last_tick = tick
        assert sample_snapshot.last_tick.price == 19550.0

    def test_negative_daily_volume_raises(self):
        with pytest.raises(ValidationError):
            MarketDataSnapshot(
                instrument="NIFTY",
                timestamp=datetime.datetime(2026, 6, 29, 5, 30, 0, tzinfo=datetime.timezone.utc),
                daily_volume=-1,
            )

    def test_metadata(self):
        snap = MarketDataSnapshot(
            instrument="NIFTY",
            timestamp=datetime.datetime(2026, 6, 29, 5, 30, 0, tzinfo=datetime.timezone.utc),
            metadata={"source": "API", "latency_ms": 45},
        )
        assert snap.metadata["source"] == "API"
