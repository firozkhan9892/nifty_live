"""Tests for indicator calculation functions."""


import numpy as np
import pytest

from alpha.intelligence.signals.exceptions import IndicatorCalculationError
from alpha.intelligence.signals.indicators import (
    atr,
    ema,
    rolling_std,
    rsi,
    sma,
    volume_average,
    vwap,
)


class TestSMA:
    def test_sma_basic(self):
        values = np.array([1.0, 2.0, 3.0, 4.0, 5.0], dtype=np.float64)
        result = sma(values, 3)
        assert np.isnan(result[0])
        assert np.isnan(result[1])
        assert result[2] == pytest.approx(2.0)
        assert result[3] == pytest.approx(3.0)
        assert result[4] == pytest.approx(4.0)

    def test_sma_insufficient_data_raises(self):
        with pytest.raises(IndicatorCalculationError, match="SMA"):
            sma(np.array([1.0, 2.0]), 5)

    def test_sma_nan_input_raises(self):
        with pytest.raises(IndicatorCalculationError, match="NaN"):
            sma(np.array([1.0, np.nan, 3.0]), 2)

    def test_sma_identity_period_1(self):
        values = np.array([5.0, 10.0, 15.0], dtype=np.float64)
        result = sma(values, 1)
        assert np.allclose(result, values)


class TestEMA:
    def test_ema_basic(self):
        values = np.array([1.0, 2.0, 3.0, 4.0, 5.0], dtype=np.float64)
        result = ema(values, 3)
        assert np.isnan(result[0])
        assert np.isnan(result[1])
        assert result[2] == pytest.approx(2.0)
        assert not np.isnan(result[3])
        assert not np.isnan(result[4])

    def test_ema_insufficient_data_raises(self):
        with pytest.raises(IndicatorCalculationError, match="EMA"):
            ema(np.array([1.0]), 5)

    def test_ema_response(self):
        values = np.array([10.0, 11.0, 12.0, 13.0, 14.0, 15.0], dtype=np.float64)
        result = ema(values, 3)
        assert result[2] == pytest.approx(11.0)
        assert result[3] > result[2]


class TestRSI:
    def test_rsi_basic(self):
        values = np.array([44.0, 44.34, 44.09, 43.61, 44.33, 44.83, 45.10,
                           45.42, 45.84, 46.08, 45.89, 46.03, 45.61, 46.28,
                           46.28, 46.00, 46.03, 46.41, 46.22, 46.21], dtype=np.float64)
        result = rsi(values, 14)
        assert not np.isnan(result[-1])
        assert 0 <= result[-1] <= 100

    def test_rsi_insufficient_data_raises(self):
        with pytest.raises(IndicatorCalculationError, match="RSI"):
            rsi(np.array([1.0, 2.0, 3.0]), 14)

    def test_rsi_all_up(self):
        values = np.arange(1.0, 21.0, dtype=np.float64)
        result = rsi(values, 14)
        assert result[-1] > 50.0
        assert result[-1] <= 100.0

    def test_rsi_all_down(self):
        values = np.arange(100.0, 79.0, -1.0, dtype=np.float64)
        result = rsi(values, 14)
        assert result[-1] < 50.0
        assert result[-1] >= 0.0

    def test_rsi_constant(self):
        values = np.full(20, 50.0, dtype=np.float64)
        result = rsi(values, 14)
        assert result[-1] == 50.0


class TestATR:
    def test_atr_basic(self):
        high = np.array([10.0, 11.0, 12.0, 13.0, 14.0, 15.0, 16.0, 17.0,
                         18.0, 19.0, 20.0, 21.0, 22.0, 23.0, 24.0, 25.0], dtype=np.float64)
        low = np.array([9.0, 10.0, 11.0, 12.0, 13.0, 14.0, 15.0, 16.0,
                        17.0, 18.0, 19.0, 20.0, 21.0, 22.0, 23.0, 24.0], dtype=np.float64)
        close = np.array([9.5, 10.5, 11.5, 12.5, 13.5, 14.5, 15.5, 16.5,
                          17.5, 18.5, 19.5, 20.5, 21.5, 22.5, 23.5, 24.5], dtype=np.float64)
        result = atr(high, low, close, 14)
        assert not np.isnan(result[-1])
        assert result[-1] > 0

    def test_atr_insufficient_data_raises(self):
        with pytest.raises(IndicatorCalculationError, match="ATR"):
            atr(np.array([1.0, 2.0]), np.array([1.0, 2.0]), np.array([1.0, 2.0]), 14)

    def test_atr_mismatched_lengths_raises(self):
        with pytest.raises(IndicatorCalculationError, match="ATR"):
            atr(np.array([1.0, 2.0, 3.0]), np.array([1.0, 2.0]), np.array([1.0, 2.0, 3.0]), 2)


class TestVWAP:
    def test_vwap_cumulative(self):
        high = np.array([10.0, 11.0, 12.0], dtype=np.float64)
        low = np.array([9.0, 10.0, 11.0], dtype=np.float64)
        close = np.array([9.5, 10.5, 11.5], dtype=np.float64)
        volume = np.array([100, 200, 300], dtype=np.float64)
        result = vwap(high, low, close, volume, period=None)
        assert not np.isnan(result[0])
        assert not np.isnan(result[-1])
        assert result[-1] > result[0]

    def test_vwap_rolling(self):
        high = np.array([10.0, 11.0, 12.0, 13.0], dtype=np.float64)
        low = np.array([9.0, 10.0, 11.0, 12.0], dtype=np.float64)
        close = np.array([9.5, 10.5, 11.5, 12.5], dtype=np.float64)
        volume = np.array([100, 200, 300, 400], dtype=np.float64)
        result = vwap(high, low, close, volume, period=2)
        assert np.isnan(result[0])
        assert not np.isnan(result[-1])

    def test_vwap_mismatched_lengths_raises(self):
        with pytest.raises(IndicatorCalculationError, match="VWAP"):
            vwap(np.array([1.0, 2.0]), np.array([1.0, 2.0]), np.array([1.0]), np.array([1.0, 2.0]))

    def test_vwap_zero_volume(self):
        high = np.array([10.0, 11.0], dtype=np.float64)
        low = np.array([9.0, 10.0], dtype=np.float64)
        close = np.array([9.5, 10.5], dtype=np.float64)
        volume = np.array([0, 0], dtype=np.float64)
        result = vwap(high, low, close, volume, period=None)
        assert np.isnan(result[0])
        assert np.isnan(result[1])


class TestVolumeAverage:
    def test_basic(self):
        vol = np.array([100, 200, 300, 400, 500], dtype=np.float64)
        result = volume_average(vol, 3)
        assert np.isnan(result[0])
        assert np.isnan(result[1])
        assert result[2] == pytest.approx(200.0)
        assert result[3] == pytest.approx(300.0)
        assert result[4] == pytest.approx(400.0)


class TestRollingStd:
    def test_basic(self):
        values = np.array([10.0, 12.0, 11.0, 13.0, 14.0], dtype=np.float64)
        result = rolling_std(values, 3)
        assert np.isnan(result[0])
        assert np.isnan(result[1])
        assert result[2] == pytest.approx(np.std([10.0, 12.0, 11.0], ddof=0))
        assert not np.isnan(result[-1])

    def test_constant_input(self):
        values = np.full(5, 10.0, dtype=np.float64)
        result = rolling_std(values, 3)
        assert result[-1] == 0.0
