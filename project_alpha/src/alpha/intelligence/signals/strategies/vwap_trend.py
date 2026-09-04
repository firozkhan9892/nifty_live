"""VWAP trend strategy.

Generates signals based on price position relative to VWAP.
Price above VWAP with recent upward momentum → bullish.
Price below VWAP with recent downward momentum → bearish.
"""

from __future__ import annotations

import numpy as np

from alpha.intelligence.market_data.models import Candle
from alpha.intelligence.signals.base import SignalStrategy, StrategyMeta
from alpha.intelligence.signals.indicators import vwap
from alpha.intelligence.signals.scoring import (
    ReasonCode,
    ScoredSignal,
    SignalDirection,
    score_signal,
)


class VwapTrendStrategy(SignalStrategy):
    """VWAP-based trend strategy.

    Compares the latest close to VWAP.  If price is consistently above
    VWAP with a positive slope, a bullish signal is generated.  The
    reverse for bearish.
    """

    def __init__(self, min_bars: int = 5, deviation_pct: float = 0.5) -> None:
        if min_bars < 2:
            raise ValueError(f"min_bars must be >= 2, got {min_bars}")
        self._min_bars = min_bars
        self._deviation_pct = deviation_pct
        self._meta = StrategyMeta(
            strategy_id="vwap_trend_v1",
            name="VWAP Trend",
            description=f"Price vs VWAP trend with {deviation_pct}% deviation threshold",
            required_lookback=min_bars + 1,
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

        high = self._to_array(candles, "high")
        low = self._to_array(candles, "low")
        close = self._to_array(candles, "close")
        volume = self._to_array(candles, "volume")

        vwap_vals = vwap(high, low, close, volume, period=None)
        last_vwap = vwap_vals[-1]
        if np.isnan(last_vwap):
            return None

        last_close = close[-1]
        deviation = ((last_close - last_vwap) / last_vwap) * 100.0
        instrument = candles[-1].instrument

        # Count consecutive closes above/below VWAP
        above_count = 0
        below_count = 0
        for i in range(len(candles) - 1, max(len(candles) - self._min_bars - 1, -1), -1):
            if not np.isnan(vwap_vals[i]):
                if close[i] > vwap_vals[i]:
                    above_count += 1
                    below_count = 0
                elif close[i] < vwap_vals[i]:
                    below_count += 1
                    above_count = 0

        # Bullish: price above VWAP with recent upward consistency
        if above_count >= self._min_bars and deviation > 0:
            confidence = _vwap_confidence(abs(deviation), above_count, self._min_bars)
            metadata = {"vwap": float(last_vwap), "deviation_pct": float(deviation), "current_price": float(last_close), "stop_loss": float(last_vwap)}
            return score_signal(
                strategy_id=self.meta.strategy_id,
                instrument=instrument,
                direction=SignalDirection.BULLISH,
                raw_confidence=confidence,
                reason_code=ReasonCode.PRICE_ABOVE_VWAP,
                reason=f"Price {last_close:.1f} above VWAP {last_vwap:.1f} "
                f"({deviation:+.2f}%) for {above_count} bars",
                metadata=metadata,
                quantity=1,
            )

        # Bearish: price below VWAP with recent downward consistency
        if below_count >= self._min_bars and deviation < 0:
            confidence = _vwap_confidence(abs(deviation), below_count, self._min_bars)
            metadata = {"vwap": float(last_vwap), "deviation_pct": float(deviation), "current_price": float(last_close), "stop_loss": float(last_vwap)}
            return score_signal(
                strategy_id=self.meta.strategy_id,
                instrument=instrument,
                direction=SignalDirection.BEARISH,
                raw_confidence=confidence,
                reason_code=ReasonCode.PRICE_BELOW_VWAP,
                reason=f"Price {last_close:.1f} below VWAP {last_vwap:.1f} "
                f"({deviation:+.2f}%) for {below_count} bars",
                metadata=metadata,
                quantity=1,
            )

        return None


def _vwap_confidence(deviation_pct: float, consecutive: int, min_bars: int) -> float:
    """Confidence increases with deviation and consecutive bar count."""
    dev_score = min(deviation_pct * 15.0, 50.0)
    streak_bonus = min((consecutive - min_bars) * 10.0, 30.0)
    return min(100.0, 25.0 + dev_score + streak_bonus)
