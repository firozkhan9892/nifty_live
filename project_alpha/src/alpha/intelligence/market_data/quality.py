"""Data-quality gates, quality state, and latency tracking for live feeds.

The feed pipeline runs every tick through :class:`TickQualityGate`, records
outcomes in a :class:`DataQualityStatus`, and measures end-to-end latency with
:class:`LatencyTracker`.  These components are provider-agnostic so they can be
unit-tested without any broker SDK.
"""

from __future__ import annotations

import datetime
import math
import statistics
from collections import deque
from collections.abc import Callable
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

from alpha.intelligence.market_data.models import Tick

NowFn = Callable[[], datetime.datetime]


def _utc_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def _as_utc_naive(dt: datetime.datetime) -> datetime.datetime:
    """Normalise any datetime to naive UTC so clock comparisons are tz-safe."""
    if dt.tzinfo is not None:
        return dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return dt


class QualityFlag(str, Enum):
    """A single data-quality problem observed on a tick or feed window."""

    INVALID = "invalid"
    DUPLICATE = "duplicate"
    OUT_OF_ORDER = "out_of_order"
    STALE = "stale"
    PRICE_JUMP = "price_jump"
    CLOCK_FUTURE = "clock_future"
    CLOCK_STALE = "clock_stale"
    MISSING_INTERVAL = "missing_interval"
    FEED_DISCONNECTED = "feed_disconnected"


class TickQualityReport(BaseModel):
    """Per-tick quality assessment result."""

    accepted: bool = Field(..., description="True if the tick should feed the candle engine")
    flags: list[QualityFlag] = Field(default_factory=list, description="Observed quality flags")
    price_jump_pct: float | None = Field(default=None, description="Detected jump magnitude")


class DataQualityStatus(BaseModel):
    """Rolling feed-wide data quality state.

    Counters are cumulative for the current feed session.  The state is
    serialisable so it can be surfaced in monitoring, evidence payloads, and
    the CLI.
    """

    healthy: bool = Field(
        default=False, description="Feed is connected, not stale, no critical flags"
    )
    feed_connected: bool = Field(default=False, description="Streaming connection is active")
    stale: bool = Field(default=True, description="No fresh tick within the stale window")
    reconnect_count: int = Field(default=0, description="Successful WebSocket reconnects")
    ticks_received: int = Field(default=0, description="Raw ticks observed")
    ticks_accepted: int = Field(default=0, description="Ticks accepted into the candle engine")
    duplicate_ticks: int = Field(default=0, description="Duplicate ticks dropped")
    out_of_order_ticks: int = Field(default=0, description="Out-of-order ticks dropped")
    stale_ticks: int = Field(default=0, description="Stale ticks dropped")
    invalid_ticks: int = Field(default=0, description="Invalid ticks dropped")
    clock_future_ticks: int = Field(
        default=0, description="Ticks rejected with a future-dated exchange timestamp"
    )
    clock_stale_ticks: int = Field(
        default=0, description="Ticks rejected with a materially stale exchange timestamp"
    )
    price_jump_ticks: int = Field(
        default=0, description="Ticks with abnormal price jumps (accepted)"
    )
    dropped_ticks: int = Field(default=0, description="Ticks dropped for any reason")
    missing_intervals: int = Field(default=0, description="Candle intervals observed missing")
    last_valid_tick_timestamp: datetime.datetime | None = Field(
        default=None,
        description="Received time of the last accepted (valid) tick — the feed heartbeat",
    )
    last_market_timestamp: datetime.datetime | None = Field(default=None)
    last_received_timestamp: datetime.datetime | None = Field(default=None)
    last_processed_timestamp: datetime.datetime | None = Field(default=None)
    last_flags: list[QualityFlag] = Field(default_factory=list)
    updated_at: datetime.datetime | None = Field(default=None)

    def update_from_report(
        self,
        report: TickQualityReport,
        *,
        market_ts: datetime.datetime | None,
        received_ts: datetime.datetime,
        processed_ts: datetime.datetime,
    ) -> None:
        """Accumulate a per-tick report into the feed-wide state."""
        self.ticks_received += 1
        self.last_market_timestamp = market_ts or received_ts
        self.last_received_timestamp = received_ts
        self.last_processed_timestamp = processed_ts
        self.last_flags = report.flags
        self.updated_at = received_ts

        if report.accepted:
            self.ticks_accepted += 1
            # The heartbeat advances only on valid ticks: a flood of rejected
            # (stale/invalid/clock-fault) data must never keep the feed "fresh".
            self.last_valid_tick_timestamp = received_ts
        else:
            self.dropped_ticks += 1

        for flag in report.flags:
            if flag is QualityFlag.DUPLICATE:
                self.duplicate_ticks += 1
            elif flag is QualityFlag.OUT_OF_ORDER:
                self.out_of_order_ticks += 1
            elif flag is QualityFlag.STALE:
                self.stale_ticks += 1
            elif flag is QualityFlag.INVALID:
                self.invalid_ticks += 1
            elif flag is QualityFlag.CLOCK_FUTURE:
                self.clock_future_ticks += 1
            elif flag is QualityFlag.CLOCK_STALE:
                self.clock_stale_ticks += 1
            elif flag is QualityFlag.PRICE_JUMP:
                self.price_jump_ticks += 1

    def mark_feed_disconnected(self, received_ts: datetime.datetime) -> None:
        """Record a feed disconnect."""
        self.feed_connected = False
        self.stale = True
        self.healthy = False
        self.last_flags = [QualityFlag.FEED_DISCONNECTED]
        self.updated_at = received_ts

    def mark_reconnected(self, received_ts: datetime.datetime, reconnect_count: int) -> None:
        """Record a successful reconnect."""
        self.feed_connected = True
        self.reconnect_count = reconnect_count
        self.updated_at = received_ts

    def mark_stale(self, stale: bool, received_ts: datetime.datetime) -> None:
        """Update the stale flag (drives the feed-level stale state)."""
        self.stale = stale
        self.healthy = self.feed_connected and not stale
        self.updated_at = received_ts

    def summary(self) -> dict[str, Any]:
        """Compact serialisable summary for evidence/monitoring payloads."""
        return {
            "healthy": self.healthy,
            "stale": self.stale,
            "feed_connected": self.feed_connected,
            "reconnect_count": self.reconnect_count,
            "ticks_received": self.ticks_received,
            "ticks_accepted": self.ticks_accepted,
            "duplicate_ticks": self.duplicate_ticks,
            "out_of_order_ticks": self.out_of_order_ticks,
            "stale_ticks": self.stale_ticks,
            "invalid_ticks": self.invalid_ticks,
            "clock_future_ticks": self.clock_future_ticks,
            "clock_stale_ticks": self.clock_stale_ticks,
            "price_jump_ticks": self.price_jump_ticks,
            "dropped_ticks": self.dropped_ticks,
            "missing_intervals": self.missing_intervals,
        }


class _TickReference:
    """Last-seen tick details for one instrument (for dup/ooop/jump checks)."""

    __slots__ = ("price", "timestamp", "sequence")

    def __init__(
        self,
        price: float,
        timestamp: datetime.datetime,
        sequence: str | int | None,
    ) -> None:
        self.price = price
        self.timestamp = timestamp
        self.sequence = sequence


class TickQualityGate:
    """Classifies each incoming tick for duplicate/out-of-order/stale/jump/clock.

    Args:
        stale_after_seconds: A tick whose market timestamp is older than this
            many seconds is flagged stale (and rejected from candle building).
        max_price_jump_pct: Absolute percentage change vs the previous tick at
            which a tick is flagged as an abnormal price jump.
        max_clock_skew_seconds: Exchange clock validation (P0-#11). Ticks that
            carry exchange clock data (``exchange_timestamp``/``tick_id``) are
            rejected when their market timestamp is this far *ahead* of the
            wall clock. A small forward skew is tolerated (clock drift).
        clock_stale_seconds: Exchange clock validation (P0-#11). Ticks that
            carry exchange clock data are rejected when their market timestamp
            is this far *behind* the wall clock (stale replay). The check
            applies to every such tick, including the first for an instrument.
        now_fn: Injectable clock (defaults to UTC now), used for tests.
    """

    def __init__(
        self,
        stale_after_seconds: float = 5.0,
        max_price_jump_pct: float = 1.5,
        max_clock_skew_seconds: float = 5.0,
        clock_stale_seconds: float = 30.0,
        now_fn: NowFn | None = None,
    ) -> None:
        self._stale_after_seconds = stale_after_seconds
        self._max_price_jump_pct = max_price_jump_pct
        self._max_clock_skew_seconds = max_clock_skew_seconds
        self._clock_stale_seconds = clock_stale_seconds
        self._now_fn = now_fn or _utc_now
        self._last: dict[str, _TickReference] = {}

    def evaluate(
        self,
        tick: Tick,
        now: datetime.datetime | None = None,
    ) -> TickQualityReport:
        """Assess a single tick.  Rejected ticks must not feed the candle engine."""
        flags: list[QualityFlag] = []
        now = _as_utc_naive(now or self._now_fn())

        price = tick.price
        if (
            price is None
            or not math.isfinite(price)
            or price <= 0
            or tick.quantity < 0
        ):
            return TickQualityReport(accepted=False, flags=[QualityFlag.INVALID])

        market_ts = _as_utc_naive(tick.exchange_timestamp or tick.timestamp)
        last = self._last.get(tick.instrument)
        detected_jump_pct: float | None = None

        # Exchange clock validation: applies only to ticks carrying exchange
        # clock data (exchange_timestamp and/or tick_id). A tick dated ahead of
        # the wall clock beyond tolerance, or behind it beyond the stale-clock
        # tolerance, is rejected regardless of position in the sequence so that
        # even the first tick of an instrument is clock-checked.
        has_exchange_clock = tick.exchange_timestamp is not None or tick.tick_id is not None
        if has_exchange_clock:
            if (market_ts - now).total_seconds() > self._max_clock_skew_seconds:
                flags.append(QualityFlag.CLOCK_FUTURE)
            if (now - market_ts).total_seconds() > self._clock_stale_seconds:
                flags.append(QualityFlag.CLOCK_STALE)

        if last is not None:
            if market_ts < last.timestamp:
                flags.append(QualityFlag.OUT_OF_ORDER)
            elif (
                last.price == price
                and last.timestamp == market_ts
                and tick.quantity >= 0
            ):
                flags.append(QualityFlag.DUPLICATE)
            elif (now - market_ts).total_seconds() > self._stale_after_seconds:
                flags.append(QualityFlag.STALE)
            else:
                if last.price > 0:
                    computed_jump = abs(price - last.price) / last.price * 100.0
                    if computed_jump > self._max_price_jump_pct:
                        flags.append(QualityFlag.PRICE_JUMP)
                        detected_jump_pct = computed_jump

        self._last[tick.instrument] = _TickReference(price, market_ts, tick.tick_id or "")

        accepted = not any(
            f in (
                QualityFlag.INVALID,
                QualityFlag.DUPLICATE,
                QualityFlag.OUT_OF_ORDER,
                QualityFlag.STALE,
                QualityFlag.CLOCK_FUTURE,
                QualityFlag.CLOCK_STALE,
            )
            for f in flags
        )
        jump_pct: float | None = detected_jump_pct if QualityFlag.PRICE_JUMP in flags else None

        return TickQualityReport(accepted=accepted, flags=flags, price_jump_pct=jump_pct)

    def reset(self) -> None:
        """Clear per-instrument tick references (e.g. after a session reset)."""
        self._last.clear()


class FeedLatency(BaseModel):
    """Latency snapshot for the most recent tick and rolling statistics."""

    feed_latency_ms: float | None = Field(
        default=None, description="Market timestamp -> received (ms)"
    )
    processing_latency_ms: float | None = Field(
        default=None, description="Received -> processed (ms)"
    )
    avg_feed_latency_ms: float | None = Field(
        default=None, description="Rolling average feed latency"
    )
    p95_feed_latency_ms: float | None = Field(
        default=None, description="Rolling 95th percentile feed latency"
    )
    market_timestamp: datetime.datetime | None = Field(default=None)
    received_timestamp: datetime.datetime | None = Field(default=None)
    processed_timestamp: datetime.datetime | None = Field(default=None)
    decision_timestamp: datetime.datetime | None = Field(default=None)


class LatencyTracker:
    """Tracks market->received->processed latency with rolling statistics.

    ``decision_timestamp`` is stamped by the consumer once a decision is made
    on the data (the feed sets it when it emits a candle event).
    """

    def __init__(self, max_samples: int = 1000) -> None:
        self._samples: deque[float] = deque(maxlen=max_samples)
        self._last_market: datetime.datetime | None = None
        self._last_received: datetime.datetime | None = None
        self._last_processed: datetime.datetime | None = None
        self._decision_timestamp: datetime.datetime | None = None

    def record(
        self,
        market: datetime.datetime,
        received: datetime.datetime,
        processed: datetime.datetime,
    ) -> None:
        """Record one tick's latency."""
        self._last_market = market
        self._last_received = received
        self._last_processed = processed
        feed_ms = max((received - market).total_seconds() * 1000.0, 0.0)
        self._samples.append(feed_ms)

    def stamp_decision(self, decision_at: datetime.datetime | None = None) -> None:
        """Record when a downstream consumer made a decision on the data."""
        self._decision_timestamp = decision_at or _utc_now()

    def feed_latency_ms(self) -> float | None:
        if self._last_market is None or self._last_received is None:
            return None
        return max((self._last_received - self._last_market).total_seconds() * 1000.0, 0.0)

    def processing_latency_ms(self) -> float | None:
        if self._last_received is None or self._last_processed is None:
            return None
        return max((self._last_processed - self._last_received).total_seconds() * 1000.0, 0.0)

    def avg_feed_latency_ms(self) -> float | None:
        if not self._samples:
            return None
        return round(statistics.fmean(self._samples), 3)

    def p95_feed_latency_ms(self) -> float | None:
        if not self._samples:
            return None
        ordered = sorted(self._samples)
        index = max(0, min(len(ordered) - 1, int(0.95 * len(ordered))))
        return round(ordered[index], 3)

    def snapshot(self) -> FeedLatency:
        """Current latency state as a serialisable model."""
        return FeedLatency(
            feed_latency_ms=self.feed_latency_ms(),
            processing_latency_ms=self.processing_latency_ms(),
            avg_feed_latency_ms=self.avg_feed_latency_ms(),
            p95_feed_latency_ms=self.p95_feed_latency_ms(),
            market_timestamp=self._last_market,
            received_timestamp=self._last_received,
            processed_timestamp=self._last_processed,
            decision_timestamp=self._decision_timestamp,
        )

    def reset(self) -> None:
        """Clear all latency samples."""
        self._samples.clear()
        self._last_market = None
        self._last_received = None
        self._last_processed = None
        self._decision_timestamp = None
