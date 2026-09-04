"""Tests for the abstract market data provider."""

import datetime

import pytest

from alpha.intelligence.market_data.provider import HistoricalCandleRequest


class TestHistoricalCandleRequest:
    def test_valid_request(self):
        req = HistoricalCandleRequest(
            instrument="NIFTY",
            interval="1d",
            from_date=datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc),
            to_date=datetime.datetime(2026, 6, 1, tzinfo=datetime.timezone.utc),
        )
        assert req.instrument == "NIFTY"

    def test_from_date_after_to_date_raises(self):
        with pytest.raises(ValueError, match="from_date must be before to_date"):
            HistoricalCandleRequest(
                instrument="NIFTY",
                interval="1d",
                from_date=datetime.datetime(2026, 6, 1, tzinfo=datetime.timezone.utc),
                to_date=datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc),
            )

    def test_equal_dates_raises(self):
        dt = datetime.datetime(2026, 6, 1, tzinfo=datetime.timezone.utc)
        with pytest.raises(ValueError, match="from_date must be before to_date"):
            HistoricalCandleRequest(
                instrument="NIFTY",
                interval="1d",
                from_date=dt,
                to_date=dt,
            )
