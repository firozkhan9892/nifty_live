"""Tests for market structure feature calculators."""

import datetime

import numpy as np
import pytest

from alpha.intelligence.features.calculators.market_structure_features import (
    BreakoutDistanceFeature,
    HigherHighLowerLowFeature,
    SupportResistanceDistanceFeature,
    TrendStrengthFeature,
)
from alpha.intelligence.market_data.models import Candle, TimeFrame


def _mc(o, h, l, c, v=1000, i=0, interval=TimeFrame.D1):
    ts = datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc) + datetime.timedelta(days=i)
    return Candle(
        instrument="NIFTY", interval=interval,
        open=float(o), high=float(h), low=float(l), close=float(c),
        volume=int(v), timestamp=ts,
    )


# ---------------------------------------------------------------------------
# HigherHighLowerLowFeature
# ---------------------------------------------------------------------------


class TestHigherHighLowerLowFeature:
    def test_insufficient_data(self):
        feat = HigherHighLowerLowFeature(lookback=5)
        c = [_mc(100, 101, 99, 100, i=k) for k in range(3)]
        result = feat.calculate(c)
        assert all(np.isnan(v.features["is_higher_high"]) for v in result)

    def test_higher_high_detected(self):
        feat = HigherHighLowerLowFeature(lookback=3)
        prices = [100, 101, 102, 103, 104, 105]
        c = [_mc(p, p + 2, p - 2, p, i=k) for k, p in enumerate(prices)]
        result = feat.calculate(c)
        assert not np.isnan(result[3].features["is_higher_high"])
        assert result[5].features["is_higher_high"] == 1.0

    def test_lower_low_detected(self):
        feat = HigherHighLowerLowFeature(lookback=3)
        prices = [105, 104, 103, 102, 101, 100]
        c = [_mc(p, p + 0.5, p - 2, p, i=k) for k, p in enumerate(prices)]
        result = feat.calculate(c)
        assert result[5].features["is_lower_low"] == 1.0

    def test_four_features(self):
        feat = HigherHighLowerLowFeature(lookback=3)
        c = [_mc(100, 101, 99, 100, i=k) for k in range(10)]
        result = feat.calculate(c)
        names = set(result[-1].features.keys())
        assert names == {"is_higher_high", "is_lower_low", "swing_up", "swing_down"}


# ---------------------------------------------------------------------------
# TrendStrengthFeature
# ---------------------------------------------------------------------------


class TestTrendStrengthFeature:
    def test_insufficient_data(self):
        feat = TrendStrengthFeature(period=5)
        c = [_mc(100, 101, 99, 100, i=k) for k in range(3)]
        result = feat.calculate(c)
        assert all(np.isnan(v.features["trend_strength_ma_5"]) for v in result)

    def test_uptrend_positive(self):
        feat = TrendStrengthFeature(period=3)
        c = [_mc(100, 101, 99, p, i=k) for k, p in enumerate([100, 105, 110, 115, 120])]
        result = feat.calculate(c)
        val = result[-1].features["trend_strength_ma_3"]
        assert val > 0

    def test_downtrend_negative(self):
        feat = TrendStrengthFeature(period=3)
        c = [_mc(100, 101, 99, p, i=k) for k, p in enumerate([120, 115, 110, 105, 100])]
        result = feat.calculate(c)
        val = result[-1].features["trend_strength_ma_3"]
        assert val < 0


# ---------------------------------------------------------------------------
# BreakoutDistanceFeature
# ---------------------------------------------------------------------------


class TestBreakoutDistanceFeature:
    def test_insufficient_data(self):
        feat = BreakoutDistanceFeature(lookback=5)
        c = [_mc(100, 101, 99, 100, i=k) for k in range(3)]
        result = feat.calculate(c)
        assert all(np.isnan(v.features.get("dist_from_high_5")) for v in result)

    def test_close_at_breakout(self):
        feat = BreakoutDistanceFeature(lookback=3)
        prices = [100, 101, 102, 103, 104, 105]
        c = [_mc(p, p + 2, p - 2, p, i=k) for k, p in enumerate(prices)]
        result = feat.calculate(c)
        assert not np.isnan(result[3].features["dist_from_high_3"])
        # close < highest_high → negative distance
        assert result[-1].features["dist_from_high_3"] < 0

    def test_close_near_low(self):
        feat = BreakoutDistanceFeature(lookback=3)
        prices = [105, 104, 103, 102, 101, 100]
        c = [_mc(p, p + 2, p - 2, p, i=k) for k, p in enumerate(prices)]
        result = feat.calculate(c)
        assert result[-1].features["dist_from_low_3"] >= 0

    def test_two_features(self):
        feat = BreakoutDistanceFeature(lookback=5)
        c = [_mc(100, 101, 99, 100, i=k) for k in range(10)]
        result = feat.calculate(c)
        names = set(result[-1].features.keys())
        assert "dist_from_high_5" in names
        assert "dist_from_low_5" in names


# ---------------------------------------------------------------------------
# SupportResistanceDistanceFeature
# ---------------------------------------------------------------------------


class TestSupportResistanceDistanceFeature:
    def test_insufficient_data_all_nan(self):
        feat = SupportResistanceDistanceFeature(lookback=50)
        c = [_mc(100, 101, 99, 100, i=k) for k in range(10)]
        result = feat.calculate(c)
        for v in result:
            assert np.isnan(v.features.get("sr_band_width_50"))
            assert np.isnan(v.features.get("sr_support_dist_50"))
            assert np.isnan(v.features.get("sr_resistance_dist_50"))

    def test_three_features(self):
        feat = SupportResistanceDistanceFeature(lookback=20)
        c = [_mc(100, 101, 99, 100, i=k) for k in range(5)]
        result = feat.calculate(c)
        names = set(result[0].features.keys())
        assert len(names) == 3

    def test_required_lookback(self):
        assert SupportResistanceDistanceFeature(lookback=50).required_lookback == 51

    def test_detects_pivot_levels(self):
        feat = SupportResistanceDistanceFeature(lookback=6)
        prices = [100, 102, 105, 103, 101, 100, 102, 104, 106, 108]
        c = [_mc(p, p + 1, p - 1, p, i=k) for k, p in enumerate(prices)]
        result = feat.calculate(c)
        v = result[6]
        assert v.features["sr_band_width_6"] == pytest.approx(7.0)
        assert v.features["sr_support_dist_6"] == pytest.approx((102 - 99) / 99 * 100.0)
        assert v.features["sr_resistance_dist_6"] == pytest.approx((102 - 106) / 106 * 100.0)
        assert v.features["sr_resistance_dist_6"] < 0 < v.features["sr_support_dist_6"]

    def test_no_look_ahead(self):
        feat = SupportResistanceDistanceFeature(lookback=3)
        c10 = [_mc(100 + k, 101 + k, 99 + k, 100 + k, i=k) for k in range(10)]
        c14 = c10 + [_mc(130, 131, 129, 130, i=k) for k in range(10, 14)]
        r10 = feat.calculate(c10)
        r14 = feat.calculate(c14)
        for v1, v2 in zip(r10, r14):
            assert v1.features.keys() == v2.features.keys()
            for name, val1 in v1.features.items():
                val2 = v2.features[name]
                if np.isnan(val1) or np.isnan(val2):
                    assert np.isnan(val1) and np.isnan(val2)
                else:
                    assert val1 == val2

    def test_values_finite_after_warmup(self):
        feat = SupportResistanceDistanceFeature(lookback=5)
        c = [_mc(100 + k, 103 + k, 98 + k, 101 + k, i=k) for k in range(30)]
        result = feat.calculate(c)
        assert all(np.isnan(v.features["sr_band_width_5"]) for v in result[:5])
        for v in result[5:]:
            for name in ("sr_band_width_5", "sr_support_dist_5", "sr_resistance_dist_5"):
                assert np.isfinite(v.features[name])
