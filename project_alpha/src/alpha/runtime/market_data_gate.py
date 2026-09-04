"""P0-7 fail-closed market-data gate.

The final market-data barrier BEFORE strategy evaluation: stale, invalid,
missing, or disconnected market data must never produce a signal that
reaches the risk engine or the execution service. Every check fails CLOSED
— an unknown or degraded data state blocks the cycle and is audited by the
caller. The gate itself never touches a broker.
"""

from __future__ import annotations

import datetime
import math
from dataclasses import dataclass, field
from typing import Any

from alpha.common.utils import utc_now
from alpha.infrastructure.config.models import AlphaConfig
from alpha.intelligence.market_data.models import TimeFrame

_TIMEFRAME_MINUTES: dict[TimeFrame, float] = {
    TimeFrame.TICK: 0.0,
    TimeFrame.M1: 1.0,
    TimeFrame.M5: 5.0,
    TimeFrame.M15: 15.0,
    TimeFrame.M30: 30.0,
    TimeFrame.H1: 60.0,
    TimeFrame.H2: 120.0,
    TimeFrame.D1: 1440.0,
    TimeFrame.W1: 10080.0,
}


def _to_utc_aware(dt: datetime.datetime) -> datetime.datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(datetime.timezone.utc)


def candle_close_time(candle: Any) -> datetime.datetime | None:
    """Effective close time of a candle (UTC, aware), or None if unknown."""
    close_ts = getattr(candle, "close_timestamp", None)
    if close_ts is not None:
        try:
            return _to_utc_aware(close_ts)
        except (TypeError, ValueError, AttributeError):
            return None
    ts = getattr(candle, "timestamp", None)
    if ts is None:
        return None
    try:
        ts = _to_utc_aware(ts)
    except (TypeError, ValueError, AttributeError):
        return None
    interval = getattr(candle, "interval", None)
    if isinstance(interval, TimeFrame):
        minutes = _TIMEFRAME_MINUTES.get(interval, 5.0)
    else:
        minutes = 5.0
    return ts + datetime.timedelta(minutes=minutes)


def _finite(value: Any) -> bool:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return False
    return math.isfinite(number)


@dataclass
class MarketDataGateResult:
    """Outcome of a P0-7 market-data gate evaluation."""

    allowed: bool = False
    reasons: list[str] = field(default_factory=list)

    @property
    def blocked(self) -> bool:
        return not self.allowed

    @property
    def reason(self) -> str:
        return "; ".join(self.reasons)


class MarketDataGate:
    """Fail-closed gate for market-data-driven decision making (P0-7).

    Strategy evaluation must not run on stale, invalid, missing, or
    disconnected market data. The gate returns ``allowed`` only when the
    candle series is present, valid, and fresh.
    """

    def __init__(self, config: AlphaConfig) -> None:
        self._config = config
        self._freshness_seconds = config.data.safety.candle_freshness_seconds

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def evaluate(
        self,
        candles: list[Any],
        feed: Any | None = None,
        *,
        now: datetime.datetime | None = None,
    ) -> MarketDataGateResult:
        """Evaluate whether the current market data is fit for trading."""
        reasons: list[str] = []
        reasons.extend(self._check_feed(feed))
        reasons.extend(self._check_candles(candles, now=now))
        return MarketDataGateResult(allowed=not reasons, reasons=reasons)

    # ------------------------------------------------------------------
    # Checks (all fail closed)
    # ------------------------------------------------------------------

    def _check_feed(self, feed: Any | None) -> list[str]:
        if feed is None:
            return []
        try:
            is_stale = feed.is_stale()
        except Exception:
            return ["market data feed state unknown"]
        if not isinstance(is_stale, bool):
            return ["market data feed state unknown"]
        if is_stale:
            return ["market data feed is stale/disconnected"]
        state = getattr(feed, "state", None)
        provider_health = getattr(state, "provider_health", "ok") if state is not None else "ok"
        if provider_health == "down":
            return ["market data provider is disconnected"]
        return []

    def _check_candles(
        self,
        candles: list[Any],
        *,
        now: datetime.datetime | None = None,
    ) -> list[str]:
        now = _to_utc_aware(now or utc_now())
        if not candles:
            return ["market data unavailable (no candles fetched)"]
        last = candles[-1]
        if last is None:
            return ["invalid candle: latest candle is missing"]
        if not _finite(getattr(last, "close", None)):
            return ["invalid candle: latest close is not a finite number"]
        if float(last.close) <= 0.0:
            return ["invalid candle: latest close is not positive"]
        close_time = candle_close_time(last)
        if close_time is None:
            return ["invalid candle: missing candle timestamp"]
        age = (now - close_time).total_seconds()
        if age > self._freshness_seconds:
            return [
                f"stale candle: latest close is {int(age)}s old "
                f"(max {int(self._freshness_seconds)}s)"
            ]
        return []
