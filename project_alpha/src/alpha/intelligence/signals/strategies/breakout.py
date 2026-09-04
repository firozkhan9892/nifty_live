"""Breakout strategy.

Generates signals when price breaks above a recent high (bullish) or
below a recent low (bearish) with volume confirmation.
"""

from __future__ import annotations

import numpy as np

from alpha.intelligence.market_data.models import Candle
from alpha.intelligence.signals.base import SignalStrategy, StrategyMeta
from alpha.intelligence.signals.indicators import volume_average
from alpha.intelligence.signals.scoring import (
    ReasonCode,
    ScoredSignal,
    SignalDirection,
    score_signal,
)


class BreakoutStrategy(SignalStrategy):
    """Near-high / near-low breakout strategy with volume confirmation.

    Configurable parameters:
        lookback: int   (default 20)  — lookback window for recent high/low
        volume_factor: float (default 1.5) — volume must exceed avg by this factor
    """

    def __init__(self, lookback: int = 20, volume_factor: float = 1.5) -> None:
        if lookback < 2:
            raise ValueError(f"lookback must be >= 2, got {lookback}")
        if volume_factor <= 1.0:
            raise ValueError(f"volume_factor must be > 1.0, got {volume_factor}")
        self._lookback = lookback
        self._volume_factor = volume_factor
        self._meta = StrategyMeta(
            strategy_id="breakout_v1",
            name="Breakout",
            description=f"Breakout over {lookback}-bar window, vol factor {volume_factor}x",
            required_lookback=lookback + 1,
        )

    @property
    def meta(self) -> StrategyMeta:
        return self._meta

    async def generate_signal(
        self,
        candles: list[Candle],
        run_id: str = "",
        request_id: str = "",
    ) -> ScoredSignal | None:
        if len(candles) < self.meta.required_lookback:
            return None

        close = self._to_array(candles, "close")
        high = self._to_array(candles, "high")
        low = self._to_array(candles, "low")
        volume = self._to_array(candles, "volume")

        window_end = len(candles) - 1
        window_start = window_end - self._lookback + 1

        recent_high = np.max(high[window_start : window_end])
        recent_low = np.min(low[window_start : window_end])

        current_close = close[-1]
        current_volume = volume[-1]

        avg_volume_arr = volume_average(volume, self._lookback)
        avg_volume = avg_volume_arr[-1]
        if np.isnan(avg_volume) or avg_volume <= 0:
            return None

        avg_range = float(np.mean(high[window_start:window_end] - low[window_start:window_end]))
        if avg_range <= 0:
            avg_range = 1.0

        instrument = candles[-1].instrument
        vol_ratio = current_volume / avg_volume
        has_volume = vol_ratio >= self._volume_factor

        # Bullish breakout
        if current_close > recent_high:
            conf = _breakout_confidence(current_close, recent_high, vol_ratio, avg_range)
            metadata = {
                "breakout_level": float(recent_high),
                "volume_ratio": float(vol_ratio),
                "lookback": self._lookback,
                "current_price": float(current_close),
                "stop_loss": float(recent_high),
            }
            rc = ReasonCode.VOLUME_CONFIRMATION if has_volume else ReasonCode.VOLUME_WEAK
            direction = SignalDirection.BULLISH if has_volume else SignalDirection.NEUTRAL
            return score_signal(
                strategy_id=self.meta.strategy_id,
                instrument=instrument,
                direction=direction,
                raw_confidence=conf,
                reason_code=rc,
                reason=f"Price {current_close:.1f} broke above recent high {recent_high:.1f} "
                f"(vol {vol_ratio:.1f}x avg)",
                metadata=metadata,
                quantity=1,
            )

        # Bearish breakout
        if current_close < recent_low:
            conf = _breakout_confidence(recent_low, current_close, vol_ratio, avg_range)
            metadata = {
                "breakout_level": float(recent_low),
                "volume_ratio": float(vol_ratio),
                "lookback": self._lookback,
                "current_price": float(current_close),
                "stop_loss": float(recent_low),
            }
            rc = ReasonCode.VOLUME_CONFIRMATION if has_volume else ReasonCode.VOLUME_WEAK
            direction = SignalDirection.BEARISH if has_volume else SignalDirection.NEUTRAL
            return score_signal(
                strategy_id=self.meta.strategy_id,
                instrument=instrument,
                direction=direction,
                raw_confidence=conf,
                reason_code=rc,
                reason=f"Price {current_close:.1f} broke below recent low {recent_low:.1f} "
                f"(vol {vol_ratio:.1f}x avg)",
                metadata=metadata,
                quantity=1,
            )

        return None


def _breakout_confidence(price: float, level: float, vol_ratio: float, avg_range: float) -> float:
    """Confidence increases with breakout magnitude and volume ratio.

    Breakout magnitude is normalised by average bar range so the
    confidence scale is independent of the instrument's absolute price.
    """
    gap = abs(price - level)
    gap_multiple = gap / avg_range if avg_range > 0 else 0.0

    base = 20.0
    gap_score = min(gap_multiple * 15.0, 50.0)
    vol_score = min((vol_ratio - 1.0) * 15.0, 30.0)
    conf = base + gap_score + vol_score
    return min(100.0, max(0.0, conf))
