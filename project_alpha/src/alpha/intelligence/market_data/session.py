"""Indian market session utilities.

Provides helpers to determine market state (open / close / pre-market /
post-market) and check for trading holidays.
"""

from __future__ import annotations

import datetime

from alpha.common.constants import MARKET_CLOSE, MARKET_OPEN


def _parse_time(value: str) -> datetime.time:
    """Parse a time string (``HH:MM``) into a ``datetime.time`` object."""
    parts = value.strip().split(":")
    return datetime.time(int(parts[0]), int(parts[1]))


def _naive_to_utc(dt: datetime.datetime, tz_offset: datetime.timedelta) -> datetime.datetime:
    """Convert a naive datetime to UTC given the local offset."""
    if dt.tzinfo is not None:
        return dt.astimezone(datetime.timezone.utc)
    local = dt.replace(tzinfo=datetime.timezone(tz_offset))
    return local.astimezone(datetime.timezone.utc)


_INDIAN_OFFSET = datetime.timedelta(hours=5, minutes=30)


class MarketSession:
    """Indian equity-derivatives session detection.

    Uses IST (UTC+5:30) for all comparisons.  Timestamps passed to
    public methods are assumed UTC unless they carry timezone info.
    """

    PRE_MARKET_START: datetime.time = datetime.time(9, 0, 0)
    REGULAR_START: datetime.time = _parse_time(MARKET_OPEN)
    REGULAR_END: datetime.time = _parse_time(MARKET_CLOSE)
    POST_MARKET_END: datetime.time = datetime.time(15, 45, 0)

    def __init__(self, holidays: set[datetime.date] | None = None) -> None:
        self._holidays = frozenset(holidays or set())

    # ------------------------------------------------------------------
    # Public queries
    # ------------------------------------------------------------------

    def is_market_open(self, dt: datetime.datetime | None = None) -> bool:
        """True during regular trading hours (9:15–15:30 IST) on a
        weekday that is not a holiday."""
        now = self._to_ist(dt or datetime.datetime.now(datetime.timezone.utc))
        return (
            self._is_weekday(now)
            and now.date() not in self._holidays
            and self.REGULAR_START <= now.time() < self.REGULAR_END
        )

    def is_pre_market(self, dt: datetime.datetime | None = None) -> bool:
        """True during pre-market session (9:00–9:15 IST) on a
        weekday that is not a holiday."""
        now = self._to_ist(dt or datetime.datetime.now(datetime.timezone.utc))
        return (
            self._is_weekday(now)
            and now.date() not in self._holidays
            and self.PRE_MARKET_START <= now.time() < self.REGULAR_START
        )

    def is_post_market(self, dt: datetime.datetime | None = None) -> bool:
        """True during post-market period (15:30–15:45 IST) on a
        weekday that is not a holiday."""
        now = self._to_ist(dt or datetime.datetime.now(datetime.timezone.utc))
        return (
            self._is_weekday(now)
            and now.date() not in self._holidays
            and self.REGULAR_END <= now.time() < self.POST_MARKET_END
        )

    def is_trading_day(self, dt: datetime.date | None = None) -> bool:
        """True if *dt* is a weekday and not a holiday."""
        day = dt or datetime.date.today()
        return self._is_weekday_d(day) and day not in self._holidays

    def is_market_closed(self, dt: datetime.datetime | None = None) -> bool:
        """Complement of all open sessions — regular, pre, and post."""
        return not (self.is_market_open(dt) or self.is_pre_market(dt) or self.is_post_market(dt))

    def next_market_open(self, after: datetime.datetime | None = None) -> datetime.datetime | None:
        """Return the next regular market open datetime (UTC), or None
        if no such day exists (in practice only for very distant dates)."""
        now = self._to_ist(after or datetime.datetime.now(datetime.timezone.utc))
        candidate = now.date()
        if now.time() >= self.REGULAR_END:
            candidate += datetime.timedelta(days=1)
        for _ in range(365):
            if self._is_weekday_d(candidate) and candidate not in self._holidays:
                break
            candidate += datetime.timedelta(days=1)
        else:
            return None
        ist = datetime.datetime.combine(candidate, self.REGULAR_START, tzinfo=datetime.timezone(self._IST_OFFSET()))
        return ist.astimezone(datetime.timezone.utc)

    def add_holiday(self, date: datetime.date) -> None:
        """Add a holiday date (in-place)."""
        self._holidays = frozenset([*self._holidays, date])

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _IST_OFFSET() -> datetime.timedelta:
        return datetime.timedelta(hours=5, minutes=30)

    @staticmethod
    def _is_weekday(dt: datetime.datetime) -> bool:
        return dt.weekday() < 5

    @staticmethod
    def _is_weekday_d(d: datetime.date) -> bool:
        return d.weekday() < 5

    @staticmethod
    def _to_ist(dt: datetime.datetime) -> datetime.datetime:
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(datetime.timezone(offset=MarketSession._IST_OFFSET()))
