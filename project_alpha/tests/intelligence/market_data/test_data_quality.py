"""Tests for the feed data-quality gates, quality state, and latency tracker.

The gates are provider-agnostic so they can be tested without any broker SDK.
"""

from __future__ import annotations

import datetime

from alpha.intelligence.market_data.models import Tick
from alpha.intelligence.market_data.quality import (
    DataQualityStatus,
    LatencyTracker,
    QualityFlag,
    TickQualityGate,
    TickQualityReport,
)

_BASE = datetime.datetime(2026, 8, 10, 5, 0, 0)  # UTC-naive


def _tick(price: float, seconds: int = 0, quantity: int = 1, instrument: str = "NIFTY") -> Tick:
    return Tick(
        instrument=instrument,
        price=price,
        quantity=quantity,
        timestamp=_BASE + datetime.timedelta(seconds=seconds),
    )


def _unvalidated_tick(price: float) -> Tick:
    """Build a Tick bypassing model validation (defence-in-depth path)."""
    return Tick.model_construct(
        instrument="NIFTY",
        price=price,
        quantity=1,
        timestamp=_BASE,
    )


def _exchange_tick(
    price: float,
    timestamp_seconds: int = 0,
    exchange_seconds: int | None = None,
    tick_id: str = "tid-1",
    quantity: int = 1,
    instrument: str = "NIFTY",
) -> Tick:
    """Build a tick carrying exchange clock data (exchange_timestamp + tick_id)."""
    ts = _BASE + datetime.timedelta(seconds=timestamp_seconds)
    ex = ts if exchange_seconds is None else _BASE + datetime.timedelta(seconds=exchange_seconds)
    return Tick(
        instrument=instrument,
        price=price,
        quantity=quantity,
        timestamp=ts,
        exchange_timestamp=ex,
        tick_id=tick_id,
    )


class TestTickQualityGate:
    def test_first_tick_accepted(self) -> None:
        gate = TickQualityGate()
        report = gate.evaluate(_tick(24000.0))
        assert report.accepted is True
        assert report.flags == []

    def test_invalid_price_rejected(self) -> None:
        gate = TickQualityGate()
        report = gate.evaluate(_unvalidated_tick(-1.0))
        assert report.accepted is False
        assert QualityFlag.INVALID in report.flags

    def test_zero_price_rejected(self) -> None:
        gate = TickQualityGate()
        report = gate.evaluate(_tick(0.0))
        assert report.accepted is False
        assert QualityFlag.INVALID in report.flags

    def test_nan_price_rejected(self) -> None:
        gate = TickQualityGate()
        report = gate.evaluate(_unvalidated_tick(float("nan")))
        assert report.accepted is False

    def test_duplicate_tick_rejected(self) -> None:
        gate = TickQualityGate()
        gate.evaluate(_tick(24000.0, seconds=1))
        report = gate.evaluate(_tick(24000.0, seconds=1))
        assert report.accepted is False
        assert QualityFlag.DUPLICATE in report.flags

    def test_out_of_order_tick_rejected(self) -> None:
        gate = TickQualityGate()
        gate.evaluate(_tick(24000.0, seconds=5))
        report = gate.evaluate(_tick(24010.0, seconds=3))
        assert report.accepted is False
        assert QualityFlag.OUT_OF_ORDER in report.flags

    def test_stale_tick_rejected(self) -> None:
        gate = TickQualityGate(stale_after_seconds=5.0)
        now = _BASE + datetime.timedelta(seconds=30)
        gate.evaluate(_tick(24000.0, seconds=8), now=now)
        report = gate.evaluate(_tick(24010.0, seconds=9), now=now)
        assert report.accepted is False
        assert QualityFlag.STALE in report.flags

    def test_fresh_tick_not_stale(self) -> None:
        gate = TickQualityGate(stale_after_seconds=5.0)
        now = _BASE + datetime.timedelta(seconds=10)
        gate.evaluate(_tick(24000.0, seconds=8), now=now)
        report = gate.evaluate(_tick(24010.0, seconds=9), now=now)
        assert report.accepted is True
        assert QualityFlag.STALE not in report.flags

    def test_price_jump_flagged_but_accepted(self) -> None:
        gate = TickQualityGate(max_price_jump_pct=1.0)
        now = _BASE + datetime.timedelta(seconds=10)
        gate.evaluate(_tick(24000.0, seconds=8), now=now)
        report = gate.evaluate(_tick(26000.0, seconds=9), now=now)
        assert report.accepted is True
        assert QualityFlag.PRICE_JUMP in report.flags
        assert report.price_jump_pct is not None
        assert report.price_jump_pct > 8.0

    def test_normal_tick_no_jump(self) -> None:
        gate = TickQualityGate(max_price_jump_pct=1.0)
        now = _BASE + datetime.timedelta(seconds=10)
        gate.evaluate(_tick(24000.0, seconds=8), now=now)
        report = gate.evaluate(_tick(24010.0, seconds=9), now=now)
        assert QualityFlag.PRICE_JUMP not in report.flags

    def test_per_instrument_reference(self) -> None:
        gate = TickQualityGate()
        gate.evaluate(_tick(24000.0, seconds=1, instrument="NIFTY"))
        report = gate.evaluate(_tick(24000.0, seconds=1, instrument="BANKNIFTY"))
        assert report.accepted is True

    def test_reset_clears_references(self) -> None:
        gate = TickQualityGate()
        gate.evaluate(_tick(24000.0, seconds=1))
        gate.reset()
        report = gate.evaluate(_tick(24000.0, seconds=1))
        assert report.accepted is True


class TestTickClockValidation:
    """P0-#11: exchange-clock validation using Tick.exchange_timestamp/tick_id.

    Applies only to ticks that carry exchange clock data (exchange_timestamp
    or tick_id), so ticks without it keep their existing behaviour. Invalid
    clock ticks must be rejected before they can update the heartbeat, form
    candles, or trigger signals.
    """

    def test_valid_exchange_tick_accepted(self) -> None:
        gate = TickQualityGate(max_clock_skew_seconds=5.0, clock_stale_seconds=30.0)
        now = _BASE + datetime.timedelta(seconds=10)
        report = gate.evaluate(_exchange_tick(24000.0, exchange_seconds=10), now=now)
        assert report.accepted is True
        assert QualityFlag.CLOCK_FUTURE not in report.flags
        assert QualityFlag.CLOCK_STALE not in report.flags

    def test_future_exchange_timestamp_rejected(self) -> None:
        gate = TickQualityGate(max_clock_skew_seconds=5.0, clock_stale_seconds=30.0)
        now = _BASE + datetime.timedelta(seconds=10)
        report = gate.evaluate(_exchange_tick(24000.0, exchange_seconds=20), now=now)
        assert report.accepted is False
        assert QualityFlag.CLOCK_FUTURE in report.flags
        assert QualityFlag.CLOCK_STALE not in report.flags

    def test_future_within_tolerance_accepted(self) -> None:
        gate = TickQualityGate(max_clock_skew_seconds=5.0, clock_stale_seconds=30.0)
        now = _BASE + datetime.timedelta(seconds=10)
        report = gate.evaluate(_exchange_tick(24000.0, exchange_seconds=13), now=now)
        assert report.accepted is True
        assert QualityFlag.CLOCK_FUTURE not in report.flags

    def test_future_exactly_at_tolerance_accepted(self) -> None:
        gate = TickQualityGate(max_clock_skew_seconds=5.0, clock_stale_seconds=30.0)
        now = _BASE + datetime.timedelta(seconds=10)
        report = gate.evaluate(_exchange_tick(24000.0, exchange_seconds=15), now=now)
        assert report.accepted is True
        assert QualityFlag.CLOCK_FUTURE not in report.flags

    def test_materially_stale_exchange_timestamp_rejected(self) -> None:
        gate = TickQualityGate(max_clock_skew_seconds=5.0, clock_stale_seconds=30.0)
        now = _BASE + datetime.timedelta(seconds=10)
        report = gate.evaluate(_exchange_tick(24000.0, exchange_seconds=-50), now=now)
        assert report.accepted is False
        assert QualityFlag.CLOCK_STALE in report.flags
        assert QualityFlag.CLOCK_FUTURE not in report.flags

    def test_stale_exactly_at_tolerance_accepted(self) -> None:
        gate = TickQualityGate(max_clock_skew_seconds=5.0, clock_stale_seconds=30.0)
        now = _BASE + datetime.timedelta(seconds=10)
        report = gate.evaluate(_exchange_tick(24000.0, exchange_seconds=-20), now=now)
        assert report.accepted is True
        assert QualityFlag.CLOCK_STALE not in report.flags

    def test_stale_beyond_tolerance_rejected(self) -> None:
        gate = TickQualityGate(max_clock_skew_seconds=5.0, clock_stale_seconds=30.0)
        now = _BASE + datetime.timedelta(seconds=10)
        report = gate.evaluate(_exchange_tick(24000.0, exchange_seconds=-21), now=now)
        assert report.accepted is False
        assert QualityFlag.CLOCK_STALE in report.flags

    def test_tick_without_exchange_clock_not_clock_checked(self) -> None:
        gate = TickQualityGate(max_clock_skew_seconds=5.0, clock_stale_seconds=30.0)
        report = gate.evaluate(_tick(24000.0, seconds=-1000), now=_BASE)
        assert report.accepted is True
        assert QualityFlag.CLOCK_FUTURE not in report.flags
        assert QualityFlag.CLOCK_STALE not in report.flags

    def test_out_of_order_preserved_with_exchange_clock(self) -> None:
        gate = TickQualityGate(max_clock_skew_seconds=5.0, clock_stale_seconds=30.0)
        now = _BASE + datetime.timedelta(seconds=10)
        gate.evaluate(_exchange_tick(24000.0, exchange_seconds=5), now=now)
        report = gate.evaluate(_exchange_tick(24010.0, exchange_seconds=3), now=now)
        assert report.accepted is False
        assert QualityFlag.OUT_OF_ORDER in report.flags

    def test_duplicate_detection_preserved_with_exchange_clock(self) -> None:
        gate = TickQualityGate(max_clock_skew_seconds=5.0, clock_stale_seconds=30.0)
        now = _BASE + datetime.timedelta(seconds=10)
        gate.evaluate(_exchange_tick(24000.0, exchange_seconds=5), now=now)
        report = gate.evaluate(_exchange_tick(24000.0, exchange_seconds=5), now=now)
        assert report.accepted is False
        assert QualityFlag.DUPLICATE in report.flags

    def test_first_exchange_tick_clock_checked(self) -> None:
        gate = TickQualityGate(max_clock_skew_seconds=5.0, clock_stale_seconds=30.0)
        now = _BASE + datetime.timedelta(seconds=10)
        report = gate.evaluate(_exchange_tick(24000.0, exchange_seconds=-100), now=now)
        assert report.accepted is False
        assert QualityFlag.CLOCK_STALE in report.flags

    def test_aware_exchange_timestamp_with_naive_clock_accepted(self) -> None:
        gate = TickQualityGate(max_clock_skew_seconds=5.0, clock_stale_seconds=30.0)
        now = _BASE + datetime.timedelta(seconds=10)
        aware_ex = _BASE.replace(tzinfo=datetime.timezone.utc) + datetime.timedelta(seconds=10)
        tick = Tick(
            instrument="NIFTY",
            price=24000.0,
            quantity=1,
            timestamp=aware_ex,
            exchange_timestamp=aware_ex,
            tick_id="tid-1",
        )
        report = gate.evaluate(tick, now=now)
        assert report.accepted is True
        assert QualityFlag.CLOCK_FUTURE not in report.flags
        assert QualityFlag.CLOCK_STALE not in report.flags

    def test_naive_exchange_timestamp_with_aware_clock_accepted(self) -> None:
        gate = TickQualityGate(max_clock_skew_seconds=5.0, clock_stale_seconds=30.0)
        aware_now = (_BASE + datetime.timedelta(seconds=10)).replace(
            tzinfo=datetime.timezone.utc
        )
        report = gate.evaluate(_exchange_tick(24000.0, exchange_seconds=10), now=aware_now)
        assert report.accepted is True
        assert QualityFlag.CLOCK_FUTURE not in report.flags
        assert QualityFlag.CLOCK_STALE not in report.flags

    def test_aware_future_exchange_timestamp_rejected(self) -> None:
        gate = TickQualityGate(max_clock_skew_seconds=5.0, clock_stale_seconds=30.0)
        now = _BASE + datetime.timedelta(seconds=10)
        aware_ex = _BASE.replace(tzinfo=datetime.timezone.utc) + datetime.timedelta(seconds=25)
        tick = Tick(
            instrument="NIFTY",
            price=24000.0,
            quantity=1,
            timestamp=aware_ex,
            exchange_timestamp=aware_ex,
            tick_id="tid-1",
        )
        report = gate.evaluate(tick, now=now)
        assert report.accepted is False
        assert QualityFlag.CLOCK_FUTURE in report.flags


class TestDataQualityStatus:
    def test_initial_state(self) -> None:
        status = DataQualityStatus()
        assert status.healthy is False
        assert status.stale is True
        assert status.ticks_received == 0

    def test_accumulates_accepted_reports(self) -> None:
        status = DataQualityStatus()
        report = TickQualityReport(accepted=True, flags=[])
        status.update_from_report(
            report,
            market_ts=_BASE,
            received_ts=_BASE + datetime.timedelta(seconds=1),
            processed_ts=_BASE + datetime.timedelta(seconds=1),
        )
        assert status.ticks_received == 1
        assert status.ticks_accepted == 1
        assert status.dropped_ticks == 0
        assert status.last_market_timestamp == _BASE

    def test_accumulates_rejected_reports(self) -> None:
        status = DataQualityStatus()
        report = TickQualityReport(
            accepted=False,
            flags=[QualityFlag.DUPLICATE, QualityFlag.OUT_OF_ORDER],
        )
        status.update_from_report(
            report,
            market_ts=_BASE,
            received_ts=_BASE,
            processed_ts=_BASE,
        )
        assert status.dropped_ticks == 1
        assert status.duplicate_ticks == 1
        assert status.out_of_order_ticks == 1

    def test_disconnect_and_reconnect(self) -> None:
        status = DataQualityStatus()
        status.mark_feed_disconnected(_BASE)
        assert status.feed_connected is False
        assert status.healthy is False
        assert status.last_flags == [QualityFlag.FEED_DISCONNECTED]
        status.mark_reconnected(_BASE, reconnect_count=3)
        assert status.feed_connected is True
        assert status.reconnect_count == 3

    def test_mark_stale_drives_healthy(self) -> None:
        status = DataQualityStatus()
        status.mark_reconnected(_BASE, reconnect_count=1)
        status.mark_stale(False, _BASE)
        assert status.healthy is True
        status.mark_stale(True, _BASE)
        assert status.healthy is False

    def test_summary_contains_counters(self) -> None:
        status = DataQualityStatus()
        status.update_from_report(
            TickQualityReport(accepted=True, flags=[QualityFlag.PRICE_JUMP]),
            market_ts=_BASE,
            received_ts=_BASE,
            processed_ts=_BASE,
        )
        summary = status.summary()
        assert summary["ticks_received"] == 1
        assert summary["price_jump_ticks"] == 1
        assert summary["healthy"] is False
        assert summary["feed_connected"] is False

    def test_last_valid_tick_timestamp_tracks_accepted(self) -> None:
        status = DataQualityStatus()
        accepted_ts = _BASE + datetime.timedelta(seconds=1)
        status.update_from_report(
            TickQualityReport(accepted=True, flags=[]),
            market_ts=_BASE,
            received_ts=accepted_ts,
            processed_ts=accepted_ts,
        )
        assert status.last_valid_tick_timestamp == accepted_ts

    def test_last_valid_tick_timestamp_not_advanced_by_rejected(self) -> None:
        status = DataQualityStatus()
        accepted_ts = _BASE + datetime.timedelta(seconds=1)
        rejected_ts = _BASE + datetime.timedelta(seconds=2)
        status.update_from_report(
            TickQualityReport(accepted=True, flags=[]),
            market_ts=_BASE,
            received_ts=accepted_ts,
            processed_ts=accepted_ts,
        )
        status.update_from_report(
            TickQualityReport(accepted=False, flags=[QualityFlag.STALE]),
            market_ts=_BASE,
            received_ts=rejected_ts,
            processed_ts=rejected_ts,
        )
        assert status.last_valid_tick_timestamp == accepted_ts

    def test_clock_fault_counters_and_no_heartbeat(self) -> None:
        status = DataQualityStatus()
        received = _BASE + datetime.timedelta(seconds=1)
        report = TickQualityReport(
            accepted=False,
            flags=[QualityFlag.CLOCK_FUTURE, QualityFlag.CLOCK_STALE],
        )
        status.update_from_report(
            report,
            market_ts=_BASE,
            received_ts=received,
            processed_ts=received,
        )
        assert status.clock_future_ticks == 1
        assert status.clock_stale_ticks == 1
        assert status.dropped_ticks == 1
        assert status.ticks_accepted == 0
        assert status.last_valid_tick_timestamp is None

    def test_summary_contains_clock_counters(self) -> None:
        status = DataQualityStatus()
        status.update_from_report(
            TickQualityReport(accepted=False, flags=[QualityFlag.CLOCK_FUTURE]),
            market_ts=_BASE,
            received_ts=_BASE,
            processed_ts=_BASE,
        )
        summary = status.summary()
        assert summary["clock_future_ticks"] == 1
        assert summary["clock_stale_ticks"] == 0


class TestLatencyTracker:
    def test_feed_latency_computed(self) -> None:
        tracker = LatencyTracker()
        market = _BASE
        received = _BASE + datetime.timedelta(milliseconds=50)
        tracker.record(market, received, _BASE + datetime.timedelta(milliseconds=60))
        assert tracker.feed_latency_ms() == 50.0
        assert tracker.processing_latency_ms() == 10.0

    def test_rolling_statistics(self) -> None:
        tracker = LatencyTracker()
        for ms in (10, 20, 30, 40):
            received = _BASE + datetime.timedelta(milliseconds=ms)
            tracker.record(_BASE, received, received)
        assert tracker.avg_feed_latency_ms() == 25.0
        assert tracker.p95_feed_latency_ms() == 40.0

    def test_decision_stamp(self) -> None:
        tracker = LatencyTracker()
        decision = _BASE + datetime.timedelta(seconds=1)
        tracker.stamp_decision(decision)
        snapshot = tracker.snapshot()
        assert snapshot.decision_timestamp == decision

    def test_empty_snapshot(self) -> None:
        tracker = LatencyTracker()
        snapshot = tracker.snapshot()
        assert snapshot.feed_latency_ms is None
        assert snapshot.avg_feed_latency_ms is None
        assert snapshot.p95_feed_latency_ms is None

    def test_reset_clears_samples(self) -> None:
        tracker = LatencyTracker()
        tracker.record(_BASE, _BASE, _BASE)
        tracker.reset()
        assert tracker.avg_feed_latency_ms() is None
        assert tracker.feed_latency_ms() is None
