"""Tests for Indian market session utilities.

Indian market timings (IST = UTC+5:30):
  Pre-market:  9:00  -  9:15 IST  =  3:30 -  3:45 UTC
  Regular:     9:15  - 15:30 IST  =  3:45 - 10:00 UTC
  Post-market: 15:30 - 15:45 IST  = 10:00 - 10:15 UTC
"""

import datetime

import pytest

from alpha.intelligence.market_data.session import MarketSession


@pytest.fixture
def session():
    return MarketSession(holidays={datetime.date(2026, 1, 26)})


class TestMarketSession:
    def test_is_market_open_during_regular_hours(self, session):
        dt = datetime.datetime(2026, 6, 29, 5, 0, 0, tzinfo=datetime.timezone.utc)
        assert session.is_market_open(dt)

    def test_is_market_open_at_open_time(self, session):
        dt = datetime.datetime(2026, 6, 29, 3, 45, 0, tzinfo=datetime.timezone.utc)
        assert session.is_market_open(dt)

    def test_is_market_closed_at_close_time(self, session):
        dt = datetime.datetime(2026, 6, 29, 10, 0, 0, tzinfo=datetime.timezone.utc)
        assert not session.is_market_open(dt)

    def test_is_market_closed_before_open(self, session):
        dt = datetime.datetime(2026, 6, 29, 3, 0, 0, tzinfo=datetime.timezone.utc)
        assert not session.is_market_open(dt)

    def test_is_market_closed_after_close(self, session):
        dt = datetime.datetime(2026, 6, 29, 11, 0, 0, tzinfo=datetime.timezone.utc)
        assert not session.is_market_open(dt)

    def test_is_pre_market(self, session):
        dt = datetime.datetime(2026, 6, 29, 3, 35, 0, tzinfo=datetime.timezone.utc)
        assert session.is_pre_market(dt)

    def test_is_pre_market_at_start(self, session):
        dt = datetime.datetime(2026, 6, 29, 3, 30, 0, tzinfo=datetime.timezone.utc)
        assert session.is_pre_market(dt)

    def test_is_not_pre_market_during_regular(self, session):
        dt = datetime.datetime(2026, 6, 29, 3, 45, 0, tzinfo=datetime.timezone.utc)
        assert not session.is_pre_market(dt)

    def test_pre_market_before_start(self, session):
        dt = datetime.datetime(2026, 6, 29, 3, 25, 0, tzinfo=datetime.timezone.utc)
        assert not session.is_pre_market(dt)

    def test_is_post_market(self, session):
        dt = datetime.datetime(2026, 6, 29, 10, 5, 0, tzinfo=datetime.timezone.utc)
        assert session.is_post_market(dt)

    def test_is_post_market_at_end(self, session):
        dt = datetime.datetime(2026, 6, 29, 10, 14, 59, tzinfo=datetime.timezone.utc)
        assert session.is_post_market(dt)

    def test_post_market_closed(self, session):
        dt = datetime.datetime(2026, 6, 29, 10, 20, 0, tzinfo=datetime.timezone.utc)
        assert not session.is_post_market(dt)

    def test_is_trading_day_weekday(self, session):
        assert session.is_trading_day(datetime.date(2026, 6, 29))

    def test_is_trading_day_saturday(self, session):
        assert not session.is_trading_day(datetime.date(2026, 7, 4))

    def test_is_trading_day_sunday(self, session):
        assert not session.is_trading_day(datetime.date(2026, 6, 28))

    def test_is_trading_day_holiday(self, session):
        assert not session.is_trading_day(datetime.date(2026, 1, 26))

    def test_is_market_closed(self, session):
        dt = datetime.datetime(2026, 6, 29, 2, 0, 0, tzinfo=datetime.timezone.utc)
        assert session.is_market_closed(dt)

    def test_market_open_during_regular_not_closed(self, session):
        dt = datetime.datetime(2026, 6, 29, 4, 30, 0, tzinfo=datetime.timezone.utc)
        assert not session.is_market_closed(dt)

    def test_next_market_open_after_hours(self, session):
        after = datetime.datetime(2026, 6, 29, 12, 0, 0, tzinfo=datetime.timezone.utc)
        next_open = session.next_market_open(after)
        assert next_open is not None
        assert next_open.weekday() < 5

    def test_next_market_open_skips_weekend(self, session):
        after = datetime.datetime(2026, 7, 4, 5, 0, 0, tzinfo=datetime.timezone.utc)
        next_open = session.next_market_open(after)
        assert next_open is not None
        assert next_open.weekday() == 0

    def test_add_holiday(self, session):
        new_hol = datetime.date(2026, 7, 5)
        session.add_holiday(new_hol)
        assert not session.is_trading_day(new_hol)

    def test_naive_datetime_treated_as_utc(self, session):
        naive = datetime.datetime(2026, 6, 29, 4, 30, 0)
        assert session.is_market_open(naive)

    def test_is_market_closed_on_holiday_during_regular_hours(self, session):
        dt = datetime.datetime(2026, 1, 26, 5, 0, 0, tzinfo=datetime.timezone.utc)
        assert not session.is_market_open(dt)

    def test_is_not_pre_market_on_holiday(self, session):
        dt = datetime.datetime(2026, 1, 26, 3, 35, 0, tzinfo=datetime.timezone.utc)
        assert not session.is_pre_market(dt)
