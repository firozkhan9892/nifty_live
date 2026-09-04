"""Indicator alignment strategy.

Generates a signal when multiple indicators align directionally:
EMA trend, RSI direction, ADX strength, volume, and VWAP position.
This fires more often than pattern-specific strategies.
"""

from __future__ import annotations

from alpha.intelligence.market_data.models import Candle
from alpha.intelligence.signals.base import SignalStrategy, StrategyMeta
from alpha.intelligence.signals.indicators import adx, atr, ema, rsi, vwap, volume_average
from alpha.intelligence.signals.scoring import (
    ReasonCode,
    ScoredSignal,
    SignalDirection,
    score_signal,
)
import numpy as np


class IndicatorAlignmentStrategy(SignalStrategy):
    """Signal when indicators align directionally.

    Fires when:
        - EMA fast/slow show clear trend
        - ADX >= min_adx (trend strength)
        - Volume >= avg volume
        - RSI confirms direction
    """

    def __init__(
        self,
        ema_fast: int = 12,
        ema_slow: int = 26,
        rsi_period: int = 14,
        adx_period: int = 14,
        min_adx: float = 20.0,
        min_vol_ratio: float = 0.8,
    ) -> None:
        self._ema_fast = ema_fast
        self._ema_slow = ema_slow
        self._rsi_period = rsi_period
        self._adx_period = adx_period
        self._min_adx = min_adx
        self._min_vol_ratio = min_vol_ratio
        self._meta = StrategyMeta(
            strategy_id="indicator_alignment_v1",
            name="Indicator Alignment",
            description=f"EMA({ema_fast}/{ema_slow}) + RSI + ADX(>={min_adx}) + Volume alignment",
            required_lookback=max(ema_slow, adx_period + 2, rsi_period + 2) + 5,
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
        instrument = candles[-1].instrument

        # Compute indicators
        ema_fast_arr = ema(close, self._ema_fast)
        ema_slow_arr = ema(close, self._ema_slow)
        rsi_arr = rsi(close, self._rsi_period)
        adx_arr = adx(high, low, close, self._adx_period)

        if np.isnan(adx_arr[-1]) or np.isnan(rsi_arr[-1]):
            return None
        if np.isnan(ema_fast_arr[-1]) or np.isnan(ema_slow_arr[-1]):
            return None

        cur_fast = ema_fast_arr[-1]
        cur_slow = ema_slow_arr[-1]
        cur_rsi = rsi_arr[-1]
        cur_adx = adx_arr[-1]
        cur_price = close[-1]

        # Volume ratio
        avg_vol = volume_average(volume, 20)
        cur_vol = volume[-1]
        avg_vol_val = avg_vol[-1] if not np.isnan(avg_vol[-1]) else 0
        vol_ratio = cur_vol / avg_vol_val if avg_vol_val > 0 else 0

        # Score each indicator direction
        score = 0
        reasons = []
        is_bull = cur_fast > cur_slow  # EMA trend
        is_bear = cur_fast < cur_slow

        # 1. EMA trend (required)
        if is_bull:
            score += 25
            reasons.append("EMA bullish")
        elif is_bear:
            score += 25
            reasons.append("EMA bearish")
        else:
            return None  # No trend = no signal

        # 2. ADX strength (required)
        if cur_adx >= self._min_adx:
            score += 25
            reasons.append(f"ADX {cur_adx:.1f}")
        else:
            return None  # Weak trend = no signal

        # 3. RSI confirmation
        if is_bull and cur_rsi > 50:
            score += 20
            reasons.append(f"RSI {cur_rsi:.0f} bullish")
        elif is_bear and cur_rsi < 50:
            score += 20
            reasons.append(f"RSI {cur_rsi:.0f} bearish")
        elif 40 <= cur_rsi <= 60:
            score += 10  # Neutral RSI is acceptable but lower score

        # 4. Volume confirmation
        if vol_ratio >= self._min_vol_ratio:
            score += 15
            reasons.append(f"Vol {vol_ratio:.1f}x")
        else:
            score += 5  # Low volume reduces confidence

        # 5. VWAP confirmation
        vwap_arr = vwap(high, low, close, volume, period=None)
        if not np.isnan(vwap_arr[-1]):
            vwap_val = vwap_arr[-1]
            if is_bull and cur_price > vwap_val:
                score += 15
                reasons.append("Above VWAP")
            elif is_bear and cur_price < vwap_val:
                score += 15
                reasons.append("Below VWAP")

        # Minimum score to generate signal
        if score < 65:
            return None

        confidence = min(100.0, float(score))
        direction = SignalDirection.BULLISH if is_bull else SignalDirection.BEARISH
        reason_code = ReasonCode.EMA_BULLISH_CROSS if is_bull else ReasonCode.EMA_BEARISH_CROSS

        return score_signal(
            strategy_id=self.meta.strategy_id,
            instrument=instrument,
            direction=direction,
            raw_confidence=confidence,
            reason_code=reason_code,
            reason=" + ".join(reasons),
            quantity=1,
            metadata={
                "ema_fast": cur_fast,
                "ema_slow": cur_slow,
                "rsi": cur_rsi,
                "adx": cur_adx,
                "vol_ratio": vol_ratio,
                "current_price": float(cur_price),
                "stop_loss": float(cur_price * 0.98) if is_bull else float(cur_price * 1.02),
            },
        )
