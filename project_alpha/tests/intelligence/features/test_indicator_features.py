"""Tests for technical indicator feature calculators."""

import datetime

import numpy as np
import pytest

from alpha.intelligence.features.calculators.indicator_features import (
    AtrNormalizedFeature,
    EmaDistanceFeature,
    RollingVolatilityFeature,
    RsiFeature,
    VolumeRatioFeature,
    VwapDistanceFeature,
)
from alpha.intelligence.market_data.models import Candle, TimeFrame


def _make_candle(o, h, l, c, volume=1000, i=0, interval=TimeFrame.D1):
    ts = datetime.datetime(2024, 1, 1, 9, 15, tzinfo=datetime.timezone.utc) + datetime.timedelta(days=i)
    return Candle(
        instrument="NIFTY", interval=interval,
        open=float(o), high=float(h), low=float(l), close=float(c),
        volume=int(volume), timestamp=ts,
    )


def _price_series(prices, volume=1000):
    return [_make_candle(p, p * 1.01, p * 0.99, p, i=i) for i, p in enumerate(prices)]


# ---------------------------------------------------------------------------
# RsiFeature
# ---------------------------------------------------------------------------


class TestRsiFeature:
    def test_insufficient_data_returns_nan(self):
        feat = RsiFeature(period=14)
        c = _price_series([100] * 5)
        result = feat.calculate(c)
        assert all(np.isnan(v.features["rsi_14"]) for v in result)

    def test_sufficient_data(self):
        feat = RsiFeature(period=3)
        c = _price_series([100, 101, 102, 103, 104, 105])
        result = feat.calculate(c)
        # RSI(3): first non-NaN at index = period (3rd candle, 0-indexed)
        for i in range(0, 3):
            assert np.isnan(result[i].features["rsi_3"])
        assert not np.isnan(result[3].features["rsi_3"])
        assert not np.isnan(result[5].features["rsi_3"])

    def test_rsi_up_trend(self):
        feat = RsiFeature(period=3)
        c = _price_series([100, 105, 110, 115, 120])
        result = feat.calculate(c)
        rsi_val = result[4].features["rsi_3"]
        assert rsi_val > 50.0

    def test_rsi_down_trend(self):
        feat = RsiFeature(period=3)
        c = _price_series([120, 115, 110, 105, 100])
        result = feat.calculate(c)
        rsi_val = result[4].features["rsi_3"]
        assert rsi_val < 50.0

    def test_name(self):
        assert RsiFeature(period=14).feature_names == ["rsi_14"]

    def test_required_lookback(self):
        assert RsiFeature(period=14).required_lookback == 16


# ---------------------------------------------------------------------------
# EmaDistanceFeature
# ---------------------------------------------------------------------------


class TestEmaDistanceFeature:
    def test_insufficient_data_nan(self):
        feat = EmaDistanceFeature(period=5)
        c = _price_series([100] * 2)
        result = feat.calculate(c)
        assert all(np.isnan(v.features["ema_dist_pct_5"]) for v in result)

    def test_sufficient_data(self):
        feat = EmaDistanceFeature(period=3)
        c = _price_series([100, 102, 104, 106, 108])
        result = feat.calculate(c)
        for i in range(0, 2):
            assert np.isnan(result[i].features["ema_dist_pct_3"])
        assert not np.isnan(result[3].features["ema_dist_pct_3"])

    def test_above_ema(self):
        feat = EmaDistanceFeature(period=3)
        c = _price_series([100] * 3 + [110])
        result = feat.calculate(c)
        assert result[3].features["ema_dist_pct_3"] > 0


# ---------------------------------------------------------------------------
# VwapDistanceFeature
# ---------------------------------------------------------------------------


class TestVwapDistanceFeature:
    def test_insufficient_data(self):
        feat = VwapDistanceFeature(period=5)
        c = _price_series([100] * 3)
        result = feat.calculate(c)
        assert all(np.isnan(v.features["vwap_dist_pct_5"]) for v in result)

    def test_sufficient_data(self):
        feat = VwapDistanceFeature(period=2)
        c = _price_series([100, 102, 104, 106])
        result = feat.calculate(c)
        assert not np.isnan(result[2].features["vwap_dist_pct_2"])

    def test_name(self):
        assert "vwap_dist_pct_20" in VwapDistanceFeature(period=20).feature_names


# ---------------------------------------------------------------------------
# AtrNormalizedFeature
# ---------------------------------------------------------------------------


class TestAtrNormalizedFeature:
    def test_insufficient_data(self):
        feat = AtrNormalizedFeature(period=5)
        c = _price_series([100] * 3)
        result = feat.calculate(c)
        assert all(np.isnan(v.features["atr_5"]) for v in result)

    def test_produces_two_features(self):
        feat = AtrNormalizedFeature(period=2)
        c = _price_series([100, 102, 104, 106, 108])
        result = feat.calculate(c)
        names = set(result[-1].features.keys())
        assert "atr_2" in names
        assert "return_over_atr_2" in names

    def test_positive_volatility(self):
        feat = AtrNormalizedFeature(period=2)
        c = _price_series([100, 101, 102, 103, 104, 105])
        result = feat.calculate(c)
        assert result[-1].features["atr_2"] > 0.0


# ---------------------------------------------------------------------------
# VolumeRatioFeature
# ---------------------------------------------------------------------------


class TestVolumeRatioFeature:
    def test_insufficient_data(self):
        feat = VolumeRatioFeature(period=5)
        c = _price_series([100] * 3)
        result = feat.calculate(c)
        assert all(np.isnan(v.features["volume_ratio_5"]) for v in result)

    def test_sufficient_data(self):
        feat = VolumeRatioFeature(period=2)
        c = _price_series([100] * 5)
        result = feat.calculate(c)
        # volume_ratio(period=2): SMA first valid at index 1, so ratio first valid at index 1
        assert np.isnan(result[0].features["volume_ratio_2"])
        for i in range(1, 5):
            assert not np.isnan(result[i].features["volume_ratio_2"])

    def test_equal_volume_ratio_1(self):
        feat = VolumeRatioFeature(period=2)
        c = [ _make_candle(100, 101, 99, 100, volume=500, i=k) for k in range(5) ]
        result = feat.calculate(c)
        for i in range(2, 5):
            assert result[i].features["volume_ratio_2"] == pytest.approx(1.0)

    def test_spike_ratio_gt_1(self):
        c = [_make_candle(100, 101, 99, 100, volume=100, i=k) for k in range(5)]
        c[-1] = _make_candle(100, 101, 99, 100, volume=500, i=4)
        feat = VolumeRatioFeature(period=2)
        result = feat.calculate(c)
        assert result[4].features["volume_ratio_2"] > 1.0


# ---------------------------------------------------------------------------
# RollingVolatilityFeature
# ---------------------------------------------------------------------------


class TestRollingVolatilityFeature:
    def test_insufficient_data(self):
        feat = RollingVolatilityFeature(window=5)
        c = _price_series([100] * 3)
        result = feat.calculate(c)
        assert all(np.isnan(v.features["volatility_5"]) for v in result)

    def test_constant_prices_zero_vol(self):
        feat = RollingVolatilityFeature(window=5)
        c = _price_series([100] * 12)
        result = feat.calculate(c)
        for i in range(0, 5):
            assert np.isnan(result[i].features["volatility_5"])
        for i in range(5, 12):
            assert result[i].features["volatility_5"] == pytest.approx(0.0, abs=1e-10)

    def test_rising_prices_positive_vol(self):
        feat = RollingVolatilityFeature(window=5)
        c = _price_series(range(100, 112))
        result = feat.calculate(c)
        for i in range(5, len(c)):
            assert result[i].features["volatility_5"] > 0.0

    def test_name(self):
        assert "volatility_20" in RollingVolatilityFeature(window=20).feature_names
