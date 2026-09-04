"""Tests for all built-in strategy implementations."""

from __future__ import annotations

import datetime

import pytest

from alpha.intelligence.market_data.models import Candle, TimeFrame
from alpha.intelligence.signals.scoring import SignalDirection
from alpha.intelligence.signals.strategies import (
    BreakoutStrategy,
    EmaCrossoverStrategy,
    RsiMeanReversionStrategy,
    VwapTrendStrategy,
)


def _candle(idx: int, open_p: float, high: float, low: float, close: float,
            volume: int = 100000) -> Candle:
    day = (idx % 28) + 1
    return Candle(
        instrument="NIFTY",
        interval=TimeFrame.D1,
        open=open_p,
        high=high,
        low=low,
        close=close,
        volume=volume,
        timestamp=datetime.datetime(2026, 6, day, 5, 0, 0, tzinfo=datetime.timezone.utc),
        is_complete=True,
    )


# ---------------------------------------------------------------------------
# EMA Crossover Strategy
# ---------------------------------------------------------------------------


class TestEmaCrossoverStrategy:
    def test_fast_above_slow_raises(self):
        with pytest.raises(ValueError, match="fast_period"):
            EmaCrossoverStrategy(fast_period=26, slow_period=12)

    async def test_insufficient_data_returns_none(self):
        strategy = EmaCrossoverStrategy(fast_period=5, slow_period=10)
        candles = [_candle(i, 100.0, 101.0, 99.0, 100.0) for i in range(5)]
        result = await strategy.generate_signal(candles)
        assert result is None

    async def test_bullish_cross(self):
        strategy = EmaCrossoverStrategy(fast_period=2, slow_period=4)
        # Downtrend: fast EMA is below slow EMA
        candles = [_candle(i, 100.0 - i, 101.0 - i, 99.0 - i, 100.0 - i) for i in range(8)]
        # Gradual reversal: fast EMA crosses above slow EMA at the last bar
        candles.append(_candle(8, 92.0, 93.0, 91.0, 92.0, volume=200000))
        candles.append(_candle(9, 92.5, 93.5, 91.5, 92.5, volume=200000))
        candles.append(_candle(10, 93.0, 94.0, 92.0, 93.0, volume=200000))
        candles.append(_candle(11, 93.5, 94.5, 92.5, 93.5, volume=200000))
        result = await strategy.generate_signal(candles)
        assert result is not None, "Expected bullish cross signal"
        assert result.direction == SignalDirection.BULLISH
        assert result.reason_code.value == "ema_bullish_cross"

    async def test_bearish_cross(self):
        strategy = EmaCrossoverStrategy(fast_period=2, slow_period=4)
        # Uptrend: fast EMA is above slow EMA
        candles = [_candle(i, 100.0 + i, 101.0 + i, 99.0 + i, 100.0 + i) for i in range(8)]
        # Gradual reversal: fast EMA crosses below slow EMA at the last bar
        candles.append(_candle(8, 108.0, 109.0, 107.0, 108.0, volume=200000))
        candles.append(_candle(9, 107.5, 108.5, 106.5, 107.5, volume=200000))
        candles.append(_candle(10, 107.0, 108.0, 106.0, 107.0, volume=200000))
        candles.append(_candle(11, 106.5, 107.5, 105.5, 106.5, volume=200000))
        result = await strategy.generate_signal(candles)
        assert result is not None, "Expected bearish cross signal"
        assert result.direction == SignalDirection.BEARISH
        assert result.reason_code.value == "ema_bearish_cross"

    async def test_no_cross_returns_none(self):
        strategy = EmaCrossoverStrategy(fast_period=3, slow_period=6)
        candles = [_candle(i, 100.0, 101.0, 99.0, 100.0) for i in range(20)]
        result = await strategy.generate_signal(candles)
        assert result is None

    def test_meta(self):
        strategy = EmaCrossoverStrategy(fast_period=5, slow_period=15)
        assert strategy.meta.strategy_id == "ema_crossover_v1"
        assert strategy.meta.required_lookback == 16


# ---------------------------------------------------------------------------
# RSI Mean Reversion Strategy
# ---------------------------------------------------------------------------


class TestRsiMeanReversionStrategy:
    def test_oversold_above_overbought_raises(self):
        with pytest.raises(ValueError, match="oversold"):
            RsiMeanReversionStrategy(oversold=70, overbought=30)

    async def test_insufficient_data_returns_none(self):
        strategy = RsiMeanReversionStrategy(period=14)
        candles = [_candle(i, 100.0, 101.0, 99.0, 100.0) for i in range(10)]
        result = await strategy.generate_signal(candles)
        assert result is None

    async def test_oversold_signal(self):
        strategy = RsiMeanReversionStrategy(period=5, oversold=30, overbought=70)
        candles = [_candle(i, 100.0, 101.0, 99.0, 100.0) for i in range(10)]
        for j in range(15):
            candles.append(_candle(10 + j, 100.0 - 5.0, 101.0 - 5.0, 90.0 - 4.0,
                                   91.0 - 4.0, volume=150000))
        result = await strategy.generate_signal(candles)
        assert result is not None
        assert result.direction == SignalDirection.BULLISH
        assert result.reason_code.value == "rsi_oversold"

    async def test_overbought_signal(self):
        strategy = RsiMeanReversionStrategy(period=5, oversold=30, overbought=70)
        candles = [_candle(i, 100.0, 101.0, 99.0, 100.0) for i in range(10)]
        for j in range(15):
            candles.append(_candle(10 + j, 100.0 + 4.0, 105.0 + 4.0, 101.0 + 4.0,
                                   104.0 + 4.0, volume=150000))
        result = await strategy.generate_signal(candles)
        assert result is not None
        assert result.direction == SignalDirection.BEARISH
        assert result.reason_code.value == "rsi_overbought"

    async def test_no_extreme_rsi_returns_none(self):
        strategy = RsiMeanReversionStrategy(period=5, oversold=30, overbought=70)
        candles = [_candle(i, 100.0, 101.0, 99.0, 100.0) for i in range(20)]
        result = await strategy.generate_signal(candles)
        assert result is None

    def test_meta(self):
        strategy = RsiMeanReversionStrategy(period=14)
        assert strategy.meta.strategy_id == "rsi_mean_reversion_v1"


# ---------------------------------------------------------------------------
# Breakout Strategy
# ---------------------------------------------------------------------------


class TestBreakoutStrategy:
    def test_invalid_lookback_raises(self):
        with pytest.raises(ValueError, match="lookback"):
            BreakoutStrategy(lookback=1)

    def test_invalid_volume_factor_raises(self):
        with pytest.raises(ValueError, match="volume_factor"):
            BreakoutStrategy(volume_factor=1.0)

    async def test_insufficient_data_returns_none(self):
        strategy = BreakoutStrategy(lookback=10)
        candles = [_candle(i, 100.0, 101.0, 99.0, 100.0) for i in range(5)]
        result = await strategy.generate_signal(candles)
        assert result is None

    async def test_bullish_breakout_with_volume(self):
        strategy = BreakoutStrategy(lookback=5, volume_factor=1.2)
        candles = [_candle(i, 100.0, 102.0, 99.0, 101.0) for i in range(10)]
        candles.append(_candle(10, 106.0, 107.0, 105.0, 106.0, volume=250000))
        result = await strategy.generate_signal(candles)
        assert result is not None
        assert result.direction == SignalDirection.BULLISH
        assert result.reason_code.value == "volume_confirmation"
        assert result.confidence >= 50.0

    async def test_bearish_breakout_with_volume(self):
        strategy = BreakoutStrategy(lookback=5, volume_factor=1.2)
        candles = [_candle(i, 105.0, 106.0, 103.0, 104.0) for i in range(10)]
        candles.append(_candle(10, 98.0, 99.0, 97.0, 98.0, volume=250000))
        result = await strategy.generate_signal(candles)
        assert result is not None
        assert result.direction == SignalDirection.BEARISH
        assert result.reason_code.value == "volume_confirmation"
        assert result.confidence >= 50.0

    async def test_breakout_without_volume_is_neutral(self):
        strategy = BreakoutStrategy(lookback=5, volume_factor=2.0)
        candles = [_candle(i, 100.0, 102.0, 99.0, 101.0) for i in range(10)]
        candles.append(_candle(10, 105.0, 106.0, 104.0, 105.5, volume=100))
        result = await strategy.generate_signal(candles)
        assert result is not None
        assert result.direction == SignalDirection.NEUTRAL
        assert result.reason_code.value == "volume_weak"

    async def test_weak_breakout_low_confidence(self):
        strategy = BreakoutStrategy(lookback=5, volume_factor=1.2)
        candles = [_candle(i, 100.0, 102.0, 99.0, 101.0) for i in range(10)]
        # Small breakout: close=103 (gap=1, ~0.33x avg_range), vol=110000 (1.1x)
        candles.append(_candle(10, 103.0, 104.0, 102.0, 103.0, volume=110000))
        result = await strategy.generate_signal(candles)
        assert result is not None
        assert result.confidence < 50.0

    async def test_strong_breakout_high_confidence(self):
        strategy = BreakoutStrategy(lookback=5, volume_factor=1.2)
        candles = [_candle(i, 100.0, 102.0, 99.0, 101.0) for i in range(10)]
        candles.append(_candle(10, 112.0, 113.0, 111.0, 112.0, volume=300000))
        result = await strategy.generate_signal(candles)
        assert result is not None
        assert result.direction == SignalDirection.BULLISH
        assert result.confidence >= 85.0

    async def test_no_breakout_returns_none(self):
        strategy = BreakoutStrategy(lookback=5)
        candles = [_candle(i, 100.0, 101.0, 99.0, 100.0) for i in range(15)]
        result = await strategy.generate_signal(candles)
        assert result is None

    def test_meta(self):
        strategy = BreakoutStrategy(lookback=20)
        assert strategy.meta.strategy_id == "breakout_v1"


class TestBreakoutConfidence:
    """Direct unit tests for _breakout_confidence formula."""

    def test_weak_breakout(self):
        from alpha.intelligence.signals.strategies.breakout import _breakout_confidence
        # gap=1, avg_range=3 → gap_multiple=0.33, vol_ratio=1.1
        conf = _breakout_confidence(103.0, 102.0, vol_ratio=1.1, avg_range=3.0)
        assert 20.0 <= conf < 35.0

    def test_moderate_breakout(self):
        from alpha.intelligence.signals.strategies.breakout import _breakout_confidence
        # gap=4, avg_range=3 → gap_multiple=1.33, vol_ratio=1.8
        conf = _breakout_confidence(106.0, 102.0, vol_ratio=1.8, avg_range=3.0)
        assert 50.0 <= conf < 70.0

    def test_strong_breakout(self):
        from alpha.intelligence.signals.strategies.breakout import _breakout_confidence
        # gap=10, avg_range=3 → gap_multiple=3.33, vol_ratio=3.0
        conf = _breakout_confidence(112.0, 102.0, vol_ratio=3.0, avg_range=3.0)
        assert conf >= 90.0

    def test_maximum_breakout(self):
        from alpha.intelligence.signals.strategies.breakout import _breakout_confidence
        # gap=20, avg_range=3 → gap_multiple=6.67 (capped), vol_ratio=5.0 (capped)
        conf = _breakout_confidence(122.0, 102.0, vol_ratio=5.0, avg_range=3.0)
        assert conf == 100.0

    def test_zero_volume_ratio(self):
        from alpha.intelligence.signals.strategies.breakout import _breakout_confidence
        # vol_ratio=1.0 → vol_score=0
        conf = _breakout_confidence(106.0, 102.0, vol_ratio=1.0, avg_range=3.0)
        assert 30.0 <= conf < 50.0

    def test_scale_independence(self):
        """Same gap_multiple produces same confidence regardless of price level."""
        from alpha.intelligence.signals.strategies.breakout import _breakout_confidence
        # NIFTY: gap=100, avg_range=30 → gap_multiple=3.33
        conf_nifty = _breakout_confidence(24100.0, 24000.0, vol_ratio=2.0, avg_range=30.0)
        # Stock: gap=10, avg_range=3 → gap_multiple=3.33
        conf_stock = _breakout_confidence(112.0, 102.0, vol_ratio=2.0, avg_range=3.0)
        assert abs(conf_nifty - conf_stock) < 1.0


# ---------------------------------------------------------------------------
# VWAP Trend Strategy
# ---------------------------------------------------------------------------


class TestVwapTrendStrategy:
    def test_invalid_min_bars_raises(self):
        with pytest.raises(ValueError, match="min_bars"):
            VwapTrendStrategy(min_bars=1)

    async def test_insufficient_data_returns_none(self):
        strategy = VwapTrendStrategy(min_bars=5)
        candles = [_candle(i, 100.0, 101.0, 99.0, 100.0) for i in range(3)]
        result = await strategy.generate_signal(candles)
        assert result is None

    async def test_bullish_above_vwap(self):
        strategy = VwapTrendStrategy(min_bars=3, deviation_pct=0.3)
        candles = [_candle(i, 110.0, 115.0, 109.0, 114.0, volume=100000) for i in range(10)]
        result = await strategy.generate_signal(candles)
        assert result is not None
        assert result.direction == SignalDirection.BULLISH
        assert result.reason_code.value == "price_above_vwap"

    async def test_bearish_below_vwap(self):
        strategy = VwapTrendStrategy(min_bars=3, deviation_pct=0.3)
        candles = [_candle(i, 90.0, 91.0, 85.0, 86.0, volume=100000) for i in range(10)]
        result = await strategy.generate_signal(candles)
        assert result is not None
        assert result.direction == SignalDirection.BEARISH
        assert result.reason_code.value == "price_below_vwap"

    async def test_no_signal_when_price_near_vwap(self):
        strategy = VwapTrendStrategy(min_bars=3, deviation_pct=10.0)
        candles = [_candle(i, 100.0, 101.0, 99.0, 100.0, volume=100000) for i in range(10)]
        result = await strategy.generate_signal(candles)
        assert result is None

    def test_meta(self):
        strategy = VwapTrendStrategy(min_bars=5)
        assert strategy.meta.strategy_id == "vwap_trend_v1"
