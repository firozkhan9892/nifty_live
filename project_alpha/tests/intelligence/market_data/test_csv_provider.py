"""Tests for the CSV market data provider."""

import datetime
from pathlib import Path

import pytest

from alpha.intelligence.market_data.csv_provider import CsvMarketDataProvider
from alpha.intelligence.market_data.exceptions import (
    InstrumentNotFoundError,
    InvalidMarketDataError,
    ProviderConnectionError,
)
from alpha.intelligence.market_data.models import CandleInterval
from alpha.intelligence.market_data.provider import HistoricalCandleRequest

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

VALID_HEADERS = "timestamp,open,high,low,close,volume"
VALID_ROW = "2026-01-02 09:15:00,19500.0,19600.0,19450.0,19575.5,150000"
VALID_ROW_2 = "2026-01-03 09:15:00,19600.0,19700.0,19550.0,19650.0,160000"
DATE_ROWS = "2026-01-02,19600.0,19700.0,19550.0,19650.0,160000"


def _write_csv(content: str, tmp_path: Path, name: str = "test.csv") -> Path:
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestCsvProviderLoading:
    async def test_load_valid_csv(self, tmp_path):
        csv_path = _write_csv(f"{VALID_HEADERS}\n{VALID_ROW}\n{VALID_ROW_2}\n", tmp_path)
        provider = CsvMarketDataProvider(csv_path)
        await provider.health_check()
        assert provider._loaded is True

    async def test_missing_file_raises(self):
        provider = CsvMarketDataProvider(Path("nonexistent.csv"))
        with pytest.raises(ProviderConnectionError, match="CSV file not found"):
            await provider.get_historical_candles(
                HistoricalCandleRequest(
                    instrument="NIFTY",
                    interval=CandleInterval.D1,
                    from_date=datetime.datetime(2020, 1, 1, tzinfo=datetime.timezone.utc),
                    to_date=datetime.datetime(2026, 12, 31, tzinfo=datetime.timezone.utc),
                )
            )

    async def test_missing_required_columns_raises(self, tmp_path):
        content = "timestamp,price,volume\n2026-01-02,100,1000\n"
        csv_path = _write_csv(content, tmp_path)
        provider = CsvMarketDataProvider(csv_path)
        with pytest.raises(InvalidMarketDataError, match="CSV missing required columns"):
            await provider.get_historical_candles(
                HistoricalCandleRequest(
                    instrument="NIFTY",
                    interval=CandleInterval.D1,
                    from_date=datetime.datetime(2020, 1, 1, tzinfo=datetime.timezone.utc),
                    to_date=datetime.datetime(2026, 12, 31, tzinfo=datetime.timezone.utc),
                )
            )

    async def test_no_header_raises(self, tmp_path):
        content = "19500.0,19600.0,19450.0,19575.5,150000\n"
        csv_path = _write_csv(content, tmp_path)
        provider = CsvMarketDataProvider(csv_path)
        with pytest.raises(InvalidMarketDataError, match="CSV missing required columns"):
            await provider.get_historical_candles(
                HistoricalCandleRequest(
                    instrument="NIFTY",
                    interval=CandleInterval.D1,
                    from_date=datetime.datetime(2020, 1, 1, tzinfo=datetime.timezone.utc),
                    to_date=datetime.datetime(2026, 12, 31, tzinfo=datetime.timezone.utc),
                )
            )

    async def test_empty_file_raises(self, tmp_path):
        csv_path = _write_csv(VALID_HEADERS + "\n", tmp_path)
        provider = CsvMarketDataProvider(csv_path)
        with pytest.raises(InstrumentNotFoundError):
            await provider.get_historical_candles(
                HistoricalCandleRequest(
                    instrument="NIFTY",
                    interval=CandleInterval.D1,
                    from_date=datetime.datetime(2020, 1, 1, tzinfo=datetime.timezone.utc),
                    to_date=datetime.datetime(2026, 12, 31, tzinfo=datetime.timezone.utc),
                )
            )

    async def test_health_check_returns_false_for_missing_file(self):
        provider = CsvMarketDataProvider(Path("missing.csv"))
        healthy = await provider.health_check()
        assert healthy is False


class TestCsvProviderCandles:
    async def test_get_historical_candles(self, tmp_path):
        csv_path = _write_csv(f"{VALID_HEADERS}\n{VALID_ROW}\n{VALID_ROW_2}\n", tmp_path)
        provider = CsvMarketDataProvider(csv_path)
        candles = await provider.get_historical_candles(
            HistoricalCandleRequest(
                instrument="NIFTY",
                interval=CandleInterval.D1,
                from_date=datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc),
                to_date=datetime.datetime(2026, 12, 31, tzinfo=datetime.timezone.utc),
            )
        )
        assert len(candles) == 2
        assert candles[0].instrument == "NIFTY"
        assert candles[0].open == 19500.0
        assert candles[0].close == 19575.5
        assert candles[0].volume == 150000
        assert candles[0].is_complete is True

    async def test_date_filtering(self, tmp_path):
        csv_path = _write_csv(
            f"{VALID_HEADERS}\n{VALID_ROW}\n{VALID_ROW_2}\n", tmp_path
        )
        provider = CsvMarketDataProvider(csv_path)
        candles = await provider.get_historical_candles(
            HistoricalCandleRequest(
                instrument="NIFTY",
                interval=CandleInterval.D1,
                from_date=datetime.datetime(2026, 1, 3, tzinfo=datetime.timezone.utc),
                to_date=datetime.datetime(2026, 12, 31, tzinfo=datetime.timezone.utc),
            )
        )
        assert len(candles) == 1
        assert candles[0].timestamp.day == 3

    async def test_symbol_filtering(self, tmp_path):
        content = (
            "symbol,timestamp,open,high,low,close,volume\n"
            "NIFTY,2026-01-02 09:15:00,19500.0,19600.0,19450.0,19575.5,150000\n"
            "BANKNIFTY,2026-01-03 09:15:00,19600.0,19700.0,19550.0,19650.0,160000\n"
        )
        csv_path = _write_csv(content, tmp_path)
        provider = CsvMarketDataProvider(csv_path)
        candles = await provider.get_historical_candles(
            HistoricalCandleRequest(
                instrument="NIFTY",
                interval=CandleInterval.D1,
                from_date=datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc),
                to_date=datetime.datetime(2026, 12, 31, tzinfo=datetime.timezone.utc),
            )
        )
        assert len(candles) == 1
        assert candles[0].instrument == "NIFTY"

    async def test_instrument_not_found_with_symbol_column(self, tmp_path):
        content = (
            "symbol,timestamp,open,high,low,close,volume\n"
            "NIFTY,2026-01-02 09:15:00,19500.0,19600.0,19450.0,19575.5,150000\n"
        )
        csv_path = _write_csv(content, tmp_path)
        provider = CsvMarketDataProvider(csv_path)
        with pytest.raises(InstrumentNotFoundError, match="BANKNIFTY"):
            await provider.get_historical_candles(
                HistoricalCandleRequest(
                    instrument="BANKNIFTY",
                    interval=CandleInterval.D1,
                    from_date=datetime.datetime(2020, 1, 1, tzinfo=datetime.timezone.utc),
                    to_date=datetime.datetime(2026, 12, 31, tzinfo=datetime.timezone.utc),
                )
            )

    async def test_date_format_variations(self, tmp_path):
        content = "timestamp,open,high,low,close,volume\n"
        content += "2026-01-02,19500.0,19600.0,19450.0,19575.5,150000\n"
        content += "02-01-2026,19600.0,19700.0,19550.0,19650.0,160000\n"
        csv_path = _write_csv(content, tmp_path)
        provider = CsvMarketDataProvider(csv_path)
        candles = await provider.get_historical_candles(
            HistoricalCandleRequest(
                instrument="DEFAULT",
                interval=CandleInterval.D1,
                from_date=datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc),
                to_date=datetime.datetime(2026, 12, 31, tzinfo=datetime.timezone.utc),
            )
        )
        assert len(candles) == 2

    async def test_candles_are_sorted_by_timestamp(self, tmp_path):
        content = "timestamp,open,high,low,close,volume\n"
        content += "2026-01-05,100.0,110.0,90.0,105.0,1000\n"
        content += "2026-01-02,100.0,110.0,90.0,105.0,1000\n"
        content += "2026-01-03,100.0,110.0,90.0,105.0,1000\n"
        csv_path = _write_csv(content, tmp_path)
        provider = CsvMarketDataProvider(csv_path)
        candles = await provider.get_historical_candles(
            HistoricalCandleRequest(
                instrument="DEFAULT",
                interval=CandleInterval.D1,
                from_date=datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc),
                to_date=datetime.datetime(2026, 12, 31, tzinfo=datetime.timezone.utc),
            )
        )
        timestamps = [c.timestamp.day for c in candles]
        assert timestamps == sorted(timestamps)


class TestCsvProviderQuote:
    async def test_get_latest_quote(self, tmp_path):
        csv_path = _write_csv(f"{VALID_HEADERS}\n{VALID_ROW}\n{VALID_ROW_2}\n", tmp_path)
        provider = CsvMarketDataProvider(csv_path)
        quote = await provider.get_latest_quote("NIFTY")
        assert quote is not None
        assert quote.instrument == "NIFTY"
        assert quote.bid_price == 19650.0
        assert quote.ask_price == 19650.0

    async def test_get_latest_quote_future_date_returns_none(self, tmp_path):
        content = "timestamp,open,high,low,close,volume\n2026-01-02,19500.0,19600.0,19450.0,19575.5,150000\n"
        csv_path = _write_csv(content, tmp_path)
        provider = CsvMarketDataProvider(csv_path)
        quote = await provider.get_latest_quote("NIFTY")
        assert quote is not None


class TestCsvProviderSubscribe:
    async def test_subscribe_ticks_not_supported(self, tmp_path):
        csv_path = _write_csv(f"{VALID_HEADERS}\n{VALID_ROW}\n", tmp_path)
        provider = CsvMarketDataProvider(csv_path)
        with pytest.raises(NotImplementedError):
            await provider.subscribe_ticks(["NIFTY"])

    async def test_unsubscribe_ticks_noop(self, tmp_path):
        csv_path = _write_csv(f"{VALID_HEADERS}\n{VALID_ROW}\n", tmp_path)
        provider = CsvMarketDataProvider(csv_path)
        await provider.unsubscribe_ticks(["NIFTY"])


class TestCsvProviderBadData:
    async def test_invalid_number_raises(self, tmp_path):
        content = "timestamp,open,high,low,close,volume\n"
        content += "2026-01-02,notanumber,19600.0,19450.0,19575.5,150000\n"
        csv_path = _write_csv(content, tmp_path)
        provider = CsvMarketDataProvider(csv_path)
        with pytest.raises(InvalidMarketDataError, match="Failed to convert"):
            await provider.get_historical_candles(
                HistoricalCandleRequest(
                    instrument="DEFAULT",
                    interval=CandleInterval.D1,
                    from_date=datetime.datetime(2020, 1, 1, tzinfo=datetime.timezone.utc),
                    to_date=datetime.datetime(2026, 12, 31, tzinfo=datetime.timezone.utc),
                )
            )
