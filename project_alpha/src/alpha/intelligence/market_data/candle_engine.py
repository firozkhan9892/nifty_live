"""Tick-to-candle aggregation engine.

Aggregates a normalized tick stream into 1-minute candles and rolls completed
1-minute candles up to the configured higher timeframes (5m, 15m, ...).

Guarantees:
    - A candle is only marked ``is_complete=True`` when a later tick crosses
      its bucket boundary.  Incomplete candles are always ``is_complete=False``.
    - Higher-timeframe candles are only completed once the boundary is crossed,
      so strategies never act on an unfinished 5m/15m candle.
    - Out-of-order ticks that belong to an already-finished bucket are ignored
      (they can never mutate a completed candle).
    - Missing bucket intervals are detected and counted, never fabricated.

All timestamps are UTC-naive, matching the rest of the market data layer.
"""

from __future__ import annotations

import datetime
from collections import OrderedDict
from typing import Any, Callable

from alpha.intelligence.market_data.models import Candle, Tick, TimeFrame

_INTERVAL_MINUTES: dict[TimeFrame, int] = {
    TimeFrame.M1: 1,
    TimeFrame.M5: 5,
    TimeFrame.M15: 15,
    TimeFrame.M30: 30,
    TimeFrame.H1: 60,
    TimeFrame.H2: 120,
    TimeFrame.D1: 1440,
    TimeFrame.W1: 10080,
}

# Default aggregation ladder, ascending by size.
_DEFAULT_INTERVALS = (TimeFrame.M1, TimeFrame.M5, TimeFrame.M15)

CandleCallback = Callable[[Candle], Any]


def bucket_start(timestamp: datetime.datetime, interval: TimeFrame) -> datetime.datetime:
    """Floor a UTC-naive timestamp to the start of its candle bucket."""
    minutes = _INTERVAL_MINUTES[interval]
    if minutes < 1440:
        epoch = datetime.datetime(1970, 1, 1)
        delta = timestamp - epoch
        total_minutes = delta.days * 1440 + delta.seconds // 60
        floored = (total_minutes // minutes) * minutes
        return epoch + datetime.timedelta(minutes=floored)
    if minutes == 1440:
        return datetime.datetime(timestamp.year, timestamp.month, timestamp.day)
    # Weekly: bucket by the Monday of the week.
    start = timestamp - datetime.timedelta(days=timestamp.weekday())
    return datetime.datetime(start.year, start.month, start.day)


def bucket_end(timestamp: datetime.datetime, interval: TimeFrame) -> datetime.datetime:
    """Return the exclusive end of the bucket containing *timestamp*."""
    start = bucket_start(timestamp, interval)
    return start + datetime.timedelta(minutes=_INTERVAL_MINUTES[interval])


class CandleEngine:
    """Accumulates ticks into completed/incomplete candles per instrument.

    Args:
        intervals: Timeframes to aggregate (ascending).  1-minute is always
            included as the base aggregation layer.
        on_candle: Optional callback invoked with every completed candle.
        max_history: Bounded per-(instrument, interval) history retained.
    """

    def __init__(
        self,
        intervals: tuple[TimeFrame, ...] | list[TimeFrame] | None = None,
        on_candle: CandleCallback | None = None,
        max_history: int = 500,
    ) -> None:
        ladder = list(intervals) if intervals is not None else list(_DEFAULT_INTERVALS)
        if TimeFrame.M1 not in ladder:
            ladder = [TimeFrame.M1, *[iv for iv in ladder if iv is not TimeFrame.M1]]
        self._intervals: list[TimeFrame] = sorted(
            ladder, key=lambda iv: _INTERVAL_MINUTES[iv]
        )
        self._on_candle = on_candle
        self._max_history = max_history

        # In-progress (incomplete) candles: (instrument, interval) -> Candle
        self._open: dict[tuple[str, TimeFrame], Candle] = {}
        # Most recent completed candle per key
        self._last_completed: dict[tuple[str, TimeFrame], Candle] = {}
        # Completed history per key (bounded, insertion ordered)
        self._history: dict[tuple[str, TimeFrame], OrderedDict[datetime.datetime, Candle]] = {}
        # Last 1m bucket seen per instrument -> gap detection
        self._last_bucket: dict[str, datetime.datetime] = {}
        self._gaps: dict[str, int] = {}

    # ------------------------------------------------------------------
    # Ingestion
    # ------------------------------------------------------------------

    def on_tick(self, tick: Tick) -> list[Candle]:
        """Process one accepted tick.

        Returns the list of candles that completed as a result (all
        ``is_complete=True``).  Emits each completed candle through the
        ``on_candle`` callback (if configured).
        """
        completed: list[Candle] = []
        instrument = tick.instrument

        # Gap detection on the 1m ladder (missing 1-minute interval).
        one_bucket = bucket_start(tick.timestamp, TimeFrame.M1)
        last_bucket = self._last_bucket.get(instrument)
        if last_bucket is not None and one_bucket > last_bucket:
            gap_minutes = int(
                (one_bucket - last_bucket).total_seconds() // 60
            )
            if gap_minutes > 1:
                self._gaps[instrument] = self._gaps.get(instrument, 0) + (gap_minutes - 1)
        self._last_bucket[instrument] = one_bucket

        for interval in self._intervals:
            bucket = bucket_start(tick.timestamp, interval)
            key = (instrument, interval)
            open_candle = self._open.get(key)

            if open_candle is None:
                new_candle = self._new_candle(tick, bucket, interval)
                self._open[key] = new_candle
                continue

            if bucket == open_candle.timestamp:
                # Same bucket: merge the tick into the forming candle.
                open_candle.high = max(open_candle.high, tick.price)
                open_candle.low = min(open_candle.low, tick.price)
                open_candle.close = tick.price
                open_candle.volume += tick.quantity
                continue

            if bucket > open_candle.timestamp:
                # The open candle's bucket has ended -> complete it.
                finished = self._finalize(open_candle, bucket, interval)
                completed.append(finished)
                if self._on_candle is not None:
                    self._on_candle(finished)
                self._open[key] = self._new_candle(tick, bucket, interval)
                continue

            # bucket < open_candle.timestamp: out-of-order tick.  Ignore it so a
            # completed candle is never mutated by late data.
            break

        return completed

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    def current_candle(self, instrument: str, interval: TimeFrame = TimeFrame.M1) -> Candle | None:
        """The forming (incomplete) candle, or None."""
        return self._open.get((instrument, interval))

    def last_completed(self, instrument: str, interval: TimeFrame = TimeFrame.M1) -> Candle | None:
        """The most recently completed candle for (instrument, interval)."""
        return self._last_completed.get((instrument, interval))

    def completed_history(self, instrument: str, interval: TimeFrame = TimeFrame.M1) -> list[Candle]:
        """Completed candles in chronological order."""
        return list(self._history.get((instrument, interval), {}).values())

    def gap_count(self, instrument: str) -> int:
        """Number of missing 1-minute intervals detected for an instrument."""
        return self._gaps.get(instrument, 0)

    @property
    def intervals(self) -> list[TimeFrame]:
        """Configured aggregation timeframes (ascending)."""
        return list(self._intervals)

    # ------------------------------------------------------------------
    # Session helpers
    # ------------------------------------------------------------------

    def flush_open(self, instrument: str) -> list[Candle]:
        """Return open candles for *instrument* without marking them complete.

        Used at session close / shutdown.  Completed-candle consumers must
        ignore ``is_complete=False`` candles, so flushing never fabricates a
        finished candle.
        """
        result: list[Candle] = []
        for interval in self._intervals:
            candle = self._open.get((instrument, interval))
            if candle is not None:
                result.append(candle)
        return result

    def reset(self) -> None:
        """Drop all candle state (e.g. across a session boundary)."""
        self._open.clear()
        self._last_completed.clear()
        self._history.clear()
        self._last_bucket.clear()
        self._gaps.clear()

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    @classmethod
    def _new_candle(cls, tick: Tick, bucket: datetime.datetime, interval: TimeFrame) -> Candle:
        return Candle(
            instrument=tick.instrument,
            interval=interval,
            open=tick.price,
            high=tick.price,
            low=tick.price,
            close=tick.price,
            volume=tick.quantity,
            timestamp=bucket,
            is_complete=False,
        )

    def _finalize(
        self,
        candle: Candle,
        boundary: datetime.datetime,
        interval: TimeFrame,
    ) -> Candle:
        candle.close_timestamp = boundary
        candle.is_complete = True
        key = (candle.instrument, interval)
        self._last_completed[key] = candle
        bucket = self._history.setdefault(key, OrderedDict())
        bucket[candle.timestamp] = candle
        if len(bucket) > self._max_history:
            bucket.popitem(last=False)
        return candle
