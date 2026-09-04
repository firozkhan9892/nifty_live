"""Tests for the tick-to-candle aggregation engine.

Safety guarantees under test:
    - Candles are only marked complete once a later tick crosses the bucket
      boundary (never fabricated).
    - Higher-timeframe candles roll up from completed 1m candles.
    - Out-of-order ticks never mutate a completed candle.
    - Missing intervals are counted, never fabricated.
"""

from __future__ import annotations

import datetime

from alpha.intelligence.market_data.candle_engine import (
    CandleEngine,
    bucket_end,
    bucket_start,
)
from alpha.intelligence.market_data.models import Tick, TimeFrame

_T0 = datetime.datetime(2026, 8, 10, 3, 45)  # UTC-naive base


def _tick(price: float, seconds: int, quantity: int = 1) -> Tick:
    return Tick(
        instrument="NIFTY",
        price=price,
        quantity=quantity,
        timestamp=_T0 + datetime.timedelta(seconds=seconds),
    )


class TestBucketMath:
    def test_bucket_start_floors_to_minute(self) -> None:
        ts = datetime.datetime(2026, 8, 10, 3, 45, 30)
        assert bucket_start(ts, TimeFrame.M1) == datetime.datetime(2026, 8, 10, 3, 45)

    def test_bucket_start_floors_to_five_minutes(self) -> None:
        ts = datetime.datetime(2026, 8, 10, 3, 47, 30)
        assert bucket_start(ts, TimeFrame.M5) == datetime.datetime(2026, 8, 10, 3, 45)

    def test_bucket_start_floors_to_fifteen_minutes(self) -> None:
        ts = datetime.datetime(2026, 8, 10, 3, 56, 30)
        assert bucket_start(ts, TimeFrame.M15) == datetime.datetime(2026, 8, 10, 3, 45)

    def test_bucket_end_is_exclusive(self) -> None:
        ts = datetime.datetime(2026, 8, 10, 3, 45, 30)
        assert bucket_end(ts, TimeFrame.M1) == datetime.datetime(2026, 8, 10, 3, 46)
        assert bucket_end(ts, TimeFrame.M5) == datetime.datetime(2026, 8, 10, 3, 50)


class TestCandleAggregation:
    def test_single_tick_opens_incomplete_candle(self) -> None:
        engine = CandleEngine()
        completed = engine.on_tick(_tick(24000.0, 10))
        assert completed == []
        candle = engine.current_candle("NIFTY")
        assert candle is not None
        assert candle.is_complete is False
        assert candle.open == candle.high == candle.low == candle.close == 24000.0
        assert candle.volume == 1

    def test_ticks_within_bucket_update_ohlcv(self) -> None:
        engine = CandleEngine()
        engine.on_tick(_tick(24000.0, 10))
        engine.on_tick(_tick(24050.0, 20, quantity=5))
        engine.on_tick(_tick(24010.0, 30))
        candle = engine.current_candle("NIFTY")
        assert candle is not None
        assert candle.open == 24000.0
        assert candle.high == 24050.0
        assert candle.low == 24000.0
        assert candle.close == 24010.0
        assert candle.volume == 7

    def test_next_minute_completes_candle(self) -> None:
        engine = CandleEngine()
        engine.on_tick(_tick(24000.0, 10))
        completed = engine.on_tick(_tick(24020.0, 61))  # 03:46:01
        assert len(completed) == 1
        candle = completed[0]
        assert candle.is_complete is True
        assert candle.timestamp == datetime.datetime(2026, 8, 10, 3, 45)
        assert candle.close_timestamp == datetime.datetime(2026, 8, 10, 3, 46)
        assert engine.last_completed("NIFTY") is candle

    def test_completed_candle_visible_in_history(self) -> None:
        engine = CandleEngine()
        engine.on_tick(_tick(24000.0, 10))
        engine.on_tick(_tick(24020.0, 61))
        history = engine.completed_history("NIFTY")
        assert len(history) == 1
        assert history[0].is_complete is True

    def test_intervals_include_one_minute_by_default(self) -> None:
        assert TimeFrame.M1 in CandleEngine().intervals
        ladder = CandleEngine(intervals=[TimeFrame.M15, TimeFrame.M5]).intervals
        assert ladder == [TimeFrame.M1, TimeFrame.M5, TimeFrame.M15]

    def test_on_candle_callback_receives_completed(self) -> None:
        seen: list = []

        def cb(candle):
            seen.append(candle)

        engine = CandleEngine(on_candle=cb)
        engine.on_tick(_tick(24000.0, 10))
        engine.on_tick(_tick(24020.0, 61))
        assert len(seen) == 1
        assert seen[0].is_complete is True


class TestHigherTimeframes:
    def test_five_minute_candle_rolls_up_after_boundary(self) -> None:
        engine = CandleEngine(intervals=[TimeFrame.M1, TimeFrame.M5])
        # Fill the 03:45 1m candle, then open 03:46 (no 5m completion yet).
        engine.on_tick(_tick(24000.0, 10))
        engine.on_tick(_tick(24050.0, 70))
        # Open the next 1m bucket within the same 5m bucket.
        engine.on_tick(_tick(24040.0, 130))
        completed = engine.on_tick(_tick(24060.0, 310))  # 03:50:10
        five = [c for c in completed if c.interval is TimeFrame.M5]
        assert len(five) == 1
        assert five[0].is_complete is True
        assert five[0].timestamp == datetime.datetime(2026, 8, 10, 3, 45)
        assert five[0].open == 24000.0
        assert five[0].high == 24050.0
        assert five[0].low == 24000.0
        assert five[0].close == 24040.0

    def test_five_minute_not_complete_until_boundary(self) -> None:
        engine = CandleEngine(intervals=[TimeFrame.M1, TimeFrame.M5])
        for seconds in (10, 70, 130, 190, 250):
            engine.on_tick(_tick(24000.0 + seconds, seconds))
        assert engine.last_completed("NIFTY", TimeFrame.M5) is None
        current = engine.current_candle("NIFTY", TimeFrame.M5)
        assert current is not None and current.is_complete is False

    def test_incomplete_five_minute_never_complete_flag(self) -> None:
        engine = CandleEngine(intervals=[TimeFrame.M1, TimeFrame.M5])
        engine.on_tick(_tick(24000.0, 10))
        engine.on_tick(_tick(24010.0, 70))
        candle = engine.current_candle("NIFTY", TimeFrame.M5)
        assert candle is not None
        assert candle.is_complete is False


class TestOrderingAndGaps:
    def test_out_of_order_tick_ignored_after_completion(self) -> None:
        engine = CandleEngine()
        engine.on_tick(_tick(24000.0, 10))
        engine.on_tick(_tick(24050.0, 61))
        # A late tick belonging to the already-closed 03:45 bucket.
        engine.on_tick(_tick(99999.0, 20))
        candle = engine.last_completed("NIFTY")
        assert candle is not None
        assert candle.close == 24000.0
        assert candle.high == 24000.0

    def test_gap_detected_between_buckets(self) -> None:
        engine = CandleEngine()
        engine.on_tick(_tick(24000.0, 10))      # 03:45
        engine.on_tick(_tick(24050.0, 61))      # 03:46
        engine.on_tick(_tick(24060.0, 241))     # 03:49 -> jumped 03:47, 03:48
        assert engine.gap_count("NIFTY") == 2

    def test_gap_count_no_jump_when_sequential(self) -> None:
        engine = CandleEngine()
        engine.on_tick(_tick(24000.0, 10))
        engine.on_tick(_tick(24050.0, 61))
        assert engine.gap_count("NIFTY") == 0

    def test_flush_open_never_marks_complete(self) -> None:
        engine = CandleEngine()
        engine.on_tick(_tick(24000.0, 10))
        engine.on_tick(_tick(24050.0, 61))
        engine.on_tick(_tick(24040.0, 70))
        flushed = engine.flush_open("NIFTY")
        assert flushed
        assert all(c.is_complete is False for c in flushed)

    def test_reset_clears_all_state(self) -> None:
        engine = CandleEngine()
        engine.on_tick(_tick(24000.0, 10))
        engine.on_tick(_tick(24050.0, 61))
        engine.reset()
        assert engine.current_candle("NIFTY") is None
        assert engine.last_completed("NIFTY") is None
        assert engine.gap_count("NIFTY") == 0

    def test_history_bounded_by_max(self) -> None:
        engine = CandleEngine(max_history=2)
        for minute in range(5):
            engine.on_tick(_tick(24000.0 + minute, minute * 60 + 10))
            engine.on_tick(_tick(24010.0 + minute, minute * 60 + 61))
        assert len(engine.completed_history("NIFTY")) == 2
