"""EMA crossover strategy.

Generates a signal when the fast EMA crosses above (bullish) or below
(bearish) the slow EMA.
"""

from __future__ import annotations

import numpy as np

from alpha.intelligence.market_data.models import Candle
from alpha.intelligence.signals.base import SignalStrategy, StrategyMeta
from alpha.intelligence.signals.indicators import ema
from alpha.intelligence.signals.scoring import (
    ReasonCode,
    ScoredSignal,
    SignalDirection,
    score_signal,
)


class EmaCrossoverStrategy(SignalStrategy):
    """Fast EMA / slow EMA crossover strategy.

    Configurable parameters (passed via ``params`` dict):
        fast_period: int  (default 12)
        slow_period: int  (default 26)
    """

    def __init__(
        self,
        fast_period: int = 12,
        slow_period: int = 26,
    ) -> None:
        if fast_period >= slow_period:
            raise ValueError(
                f"fast_period ({fast_period}) must be less than slow_period ({slow_period})"
            )
        self._fast_period = fast_period
        self._slow_period = slow_period
        self._meta = StrategyMeta(
            strategy_id="ema_crossover_v1",
            name="EMA Crossover",
            description=f"Signal on fast EMA ({fast_period}) crossing slow EMA ({slow_period})",
            required_lookback=slow_period + 1,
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
        fast = ema(close, self._fast_period)
        slow = ema(close, self._slow_period)

        # Need the last two non-NaN values for the crossover check
        valid = ~(np.isnan(fast) | np.isnan(slow))
        indices = np.where(valid)[0]
        if len(indices) < 2:
            return None

        prev_fast = fast[indices[-2]]
        prev_slow = slow[indices[-2]]
        curr_fast = fast[indices[-1]]
        curr_slow = slow[indices[-1]]

        instrument = candles[-1].instrument
        price = float(candles[-1].close)

        # Bullish cross: fast crosses above slow
        if prev_fast <= prev_slow and curr_fast > curr_slow:
            confidence = min(100.0, _cross_confidence(curr_fast, curr_slow))
            return score_signal(
                strategy_id=self.meta.strategy_id,
                instrument=instrument,
                direction=SignalDirection.BULLISH,
                raw_confidence=confidence,
                reason_code=ReasonCode.EMA_BULLISH_CROSS,
                reason=f"EMA({self._fast_period}) crossed above EMA({self._slow_period})",
                quantity=1,
                metadata={"current_price": price, "stop_loss": price * 0.98},
            )

        # Bearish cross: fast crosses below slow
        if prev_fast >= prev_slow and curr_fast < curr_slow:
            confidence = min(100.0, _cross_confidence(curr_slow, curr_fast))
            return score_signal(
                strategy_id=self.meta.strategy_id,
                instrument=instrument,
                direction=SignalDirection.BEARISH,
                raw_confidence=confidence,
                reason_code=ReasonCode.EMA_BEARISH_CROSS,
                reason=f"EMA({self._fast_period}) crossed below EMA({self._slow_period})",
                quantity=1,
                metadata={"current_price": price, "stop_loss": price * 1.02},
            )

        return None


def _cross_confidence(above: float, below: float) -> float:
    """Confidence proportional to the relative gap between EMAs."""
    if below == 0.0:
        return 50.0
    gap_pct = abs(above - below) / below * 100.0
    return min(100.0, gap_pct * 5.0 + 40.0)
