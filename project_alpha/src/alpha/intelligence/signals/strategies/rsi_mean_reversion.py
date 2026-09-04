"""RSI mean-reversion strategy.

Generates signals when RSI enters oversold (bullish) or overbought
(bearish) territory.
"""

from __future__ import annotations

import numpy as np

from alpha.intelligence.market_data.models import Candle
from alpha.intelligence.signals.base import SignalStrategy, StrategyMeta
from alpha.intelligence.signals.indicators import rsi
from alpha.intelligence.signals.scoring import (
    ReasonCode,
    ScoredSignal,
    SignalDirection,
    score_signal,
)


class RsiMeanReversionStrategy(SignalStrategy):
    """RSI mean-reversion strategy.

    Configurable parameters:
        period: int          (default 14)
        oversold: int        (default 30)  — RSI below this is oversold
        overbought: int      (default 70)  — RSI above this is overbought
    """

    def __init__(
        self,
        period: int = 14,
        oversold: int = 30,
        overbought: int = 70,
    ) -> None:
        if oversold >= overbought:
            raise ValueError(f"oversold ({oversold}) must be less than overbought ({overbought})")
        self._period = period
        self._oversold = oversold
        self._overbought = overbought
        self._meta = StrategyMeta(
            strategy_id="rsi_mean_reversion_v1",
            name="RSI Mean Reversion",
            description=f"Mean reversion on RSI({period}); oversold={oversold}, overbought={overbought}",
            required_lookback=period + 2,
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
        rsi_values = rsi(close, self._period)

        last_rsi = rsi_values[-1]
        if np.isnan(last_rsi):
            return None

        instrument = candles[-1].instrument
        prev_rsi = rsi_values[-2]
        price = candles[-1].close

        # Oversold bounce
        if last_rsi <= self._oversold:
            confidence = _rsi_confidence(last_rsi, self._oversold, is_oversold=True)
            metadata = {"rsi": float(last_rsi), "price": price, "current_price": float(price), "stop_loss": price * 0.98}
            return score_signal(
                strategy_id=self.meta.strategy_id,
                instrument=instrument,
                direction=SignalDirection.BULLISH,
                raw_confidence=confidence,
                reason_code=ReasonCode.RSI_OVERSOLD,
                reason=f"RSI({self._period}) oversold: {last_rsi:.1f}",
                metadata=metadata,
                quantity=1,
            )

        # Overbought pullback
        if last_rsi >= self._overbought:
            confidence = _rsi_confidence(last_rsi, self._overbought, is_oversold=False)
            metadata = {"rsi": float(last_rsi), "price": price, "current_price": float(price), "stop_loss": price * 1.02}
            return score_signal(
                strategy_id=self.meta.strategy_id,
                instrument=instrument,
                direction=SignalDirection.BEARISH,
                raw_confidence=confidence,
                reason_code=ReasonCode.RSI_OVERBOUGHT,
                reason=f"RSI({self._period}) overbought: {last_rsi:.1f}",
                metadata=metadata,
                quantity=1,
            )

        # RSI crosses above 50 (bullish momentum shift)
        if not np.isnan(prev_rsi) and prev_rsi <= 50.0 < last_rsi:
            metadata = {"rsi": float(last_rsi), "prev_rsi": float(prev_rsi), "price": price, "current_price": float(price), "stop_loss": price * 0.98}
            return score_signal(
                strategy_id=self.meta.strategy_id,
                instrument=instrument,
                direction=SignalDirection.BULLISH,
                raw_confidence=45.0,
                reason_code=ReasonCode.RSI_MID_CROSS,
                reason=f"RSI({self._period}) crossed above 50",
                metadata=metadata,
                quantity=1,
            )

        # RSI crosses below 50 (bearish momentum shift)
        if not np.isnan(prev_rsi) and prev_rsi >= 50.0 > last_rsi:
            metadata = {"rsi": float(last_rsi), "prev_rsi": float(prev_rsi), "price": price, "current_price": float(price), "stop_loss": price * 1.02}
            return score_signal(
                strategy_id=self.meta.strategy_id,
                instrument=instrument,
                direction=SignalDirection.BEARISH,
                raw_confidence=45.0,
                reason_code=ReasonCode.RSI_MID_CROSS,
                reason=f"RSI({self._period}) crossed below 50",
                metadata=metadata,
                quantity=1,
            )

        return None


def _rsi_confidence(rsi_value: float, threshold: float, is_oversold: bool) -> float:
    """Confidence increases the further RSI is beyond the threshold."""
    distance = abs(rsi_value - threshold)
    if is_oversold:
        # Below threshold: lower RSI → higher confidence
        return min(100.0, 40.0 + distance * 3.0)
    else:
        # Above threshold: higher RSI → higher confidence
        return min(100.0, 40.0 + distance * 3.0)
