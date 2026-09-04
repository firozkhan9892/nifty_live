"""Tests for price/return feature calculators."""

import datetime

import numpy as np
import pytest

from alpha.intelligence.features.calculators.price_features import (
    CandleBodyFeature,
    CandleRangeFeature,
    GapFeature,
    LogReturnFeature,
    PercentReturnFeature,
    RollingReturnFeature,
)
from alpha.intelligence.market_data.models import Candle, TimeFrame


def _make_candle(open_, high, low, close, volume=1000, i=0, interval=TimeFrame.D1):
    ts = datetime.datetime(2024, 1, 1, 9, 15, tzinfo=datetime.timezone.utc) + datetime.timedelta(days=i)
    return Candle(
        instrument="NIFTY",
        interval=interval,
        open=float(open_),
        high=float(high),
        low=float(low),
        close=float(close),
        volume=int(volume),
        timestamp=ts,
    )


def _candles_from_prices(prices, volume=1000):
    return [_make_candle(p, p * 1.01, p * 0.99, p, volume=volume, i=i) for i, p in enumerate(prices)]


# ---------------------------------------------------------------------------
# LogReturnFeature
# ---------------------------------------------------------------------------


class TestLogReturnFeature:
    def test_single_candle_returns_nan(self):
        feat = LogReturnFeature(period=1)
        c = [_make_candle(100, 101, 99, 100, i=0)]
        result = feat.calculate(c)
        assert np.isnan(result[0].features["log_return_1"])

    def test_two_candles_returns_log_return(self):
        feat = LogReturnFeature(period=1)
        c = [_make_candle(100, 101, 99, 100, i=0), _make_candle(100, 102, 98, 110, i=1)]
        result = feat.calculate(c)
        assert not np.isnan(result[1].features["log_return_1"])
        expected = float(np.log(110.0 / 100.0))
        assert result[1].features["log_return_1"] == pytest.approx(expected)

    def test_period_2_requires_3_candles(self):
        feat = LogReturnFeature(period=2)
        c = [_make_candle(100, 101, 99, 100, i=k) for k in range(3)]
        result = feat.calculate(c)
        assert np.isnan(result[0].features["log_return_2"])
        assert np.isnan(result[1].features["log_return_2"])
        assert not np.isnan(result[2].features["log_return_2"])

    def test_feature_name(self):
        assert LogReturnFeature(period=1).feature_names == ["log_return_1"]
        assert LogReturnFeature(period=5).feature_names == ["log_return_5"]

    def test_required_lookback(self):
        assert LogReturnFeature(period=1).required_lookback == 2

    def test_deterministic(self):
        feat = LogReturnFeature(period=1)
        c = [_make_candle(100, 101, 99, p, i=k) for k, p in enumerate([100, 105, 110])]
        r1 = feat.calculate(c)
        r2 = feat.calculate(c)
        for v1, v2 in zip(r1, r2):
            for k in v1.features:
                if np.isnan(v1.features[k]) and np.isnan(v2.features[k]):
                    continue
                assert v1.features[k] == v2.features[k]


# ---------------------------------------------------------------------------
# PercentReturnFeature
# ---------------------------------------------------------------------------


class TestPercentReturnFeature:
    def test_period_1(self):
        feat = PercentReturnFeature(period=1)
        c = [_make_candle(100, 101, 99, 100, i=0), _make_candle(110, 111, 109, 110, i=1)]
        result = feat.calculate(c)
        assert np.isnan(result[0].features["pct_return_1"])
        assert result[1].features["pct_return_1"] == pytest.approx(10.0)

    def test_period_5(self):
        feat = PercentReturnFeature(period=5)
        c = [_make_candle(100, 101, 99, p, i=k) for k, p in enumerate(range(100, 120))]
        result = feat.calculate(c)
        for i in range(5):
            assert np.isnan(result[i].features["pct_return_5"])
        assert not np.isnan(result[5].features["pct_return_5"])


# ---------------------------------------------------------------------------
# RollingReturnFeature
# ---------------------------------------------------------------------------


class TestRollingReturnFeature:
    def test_window_produces_values(self):
        feat = RollingReturnFeature(window=3)
        c = [_make_candle(100, 101, 99, p, i=k) for k, p in enumerate([100, 102, 104, 106, 108])]
        result = feat.calculate(c)
        assert np.isnan(result[0].features["rolling_return_3"])
        assert np.isnan(result[1].features["rolling_return_3"])
        assert np.isnan(result[2].features["rolling_return_3"])
        assert not np.isnan(result[3].features["rolling_return_3"])

    def test_positive_trend(self):
        feat = RollingReturnFeature(window=2)
        c = [_make_candle(100, 101, 99, p, i=k) for k, p in enumerate([100, 105, 110])]
        result = feat.calculate(c)
        val = result[2].features["rolling_return_2"]
        assert val > 0


# ---------------------------------------------------------------------------
# CandleBodyFeature
# ---------------------------------------------------------------------------


class TestCandleBodyFeature:
    def test_bullish(self):
        c = [_make_candle(100, 110, 90, 105, i=0)]
        result = CandleBodyFeature().calculate(c)
        assert result[0].features["candle_is_bullish"] == 1.0
        assert 0 <= result[0].features["candle_body_frac"] <= 1.0

    def test_bearish(self):
        c = [_make_candle(105, 110, 90, 90, i=0)]
        result = CandleBodyFeature().calculate(c)
        assert result[0].features["candle_is_bullish"] == 0.0

    def test_doji_zero_range(self):
        c = [_make_candle(100, 100, 100, 100, i=0)]
        result = CandleBodyFeature().calculate(c)
        assert result[0].features["candle_body_frac"] == 0.0

    def test_feature_names(self):
        assert CandleBodyFeature().feature_names == ["candle_body_frac", "candle_is_bullish"]

    def test_lookback(self):
        assert CandleBodyFeature().required_lookback == 1


# ---------------------------------------------------------------------------
# CandleRangeFeature
# ---------------------------------------------------------------------------


class TestCandleRangeFeature:
    def test_positive_range(self):
        c = [_make_candle(100, 110, 90, 105, i=0)]
        result = CandleRangeFeature().calculate(c)
        assert result[0].features["candle_range_pts"] == 20.0
        assert result[0].features["candle_range_pct"] == pytest.approx(20.0 / 105 * 100)

    def test_zero_range(self):
        c = [_make_candle(100, 100, 100, 100, i=0)]
        result = CandleRangeFeature().calculate(c)
        assert result[0].features["candle_range_pts"] == 0.0
        assert result[0].features["candle_range_pct"] == 0.0

    def test_feature_names(self):
        names = CandleRangeFeature().feature_names
        assert "candle_range_pts" in names
        assert "candle_range_pct" in names


# ---------------------------------------------------------------------------
# GapFeature
# ---------------------------------------------------------------------------


class TestGapFeature:
    def test_first_candle_nan(self):
        c = [_make_candle(100, 101, 99, 100, i=0)]
        result = GapFeature().calculate(c)
        assert np.isnan(result[0].features["gap_pct"])
        assert np.isnan(result[0].features["gap_up"])

    def test_gap_up(self):
        c = [
            _make_candle(100, 101, 99, 100, i=0),
            _make_candle(105, 106, 104, 105, i=1),
        ]
        result = GapFeature().calculate(c)
        gap = (105 - 100) / 100 * 100
        assert result[1].features["gap_pct"] == pytest.approx(gap)
        assert result[1].features["gap_up"] == 1.0

    def test_gap_down(self):
        c = [
            _make_candle(100, 101, 99, 100, i=0),
            _make_candle(95, 96, 94, 95, i=1),
        ]
        result = GapFeature().calculate(c)
        assert result[1].features["gap_up"] == 0.0

    def test_feature_names(self):
        assert set(GapFeature().feature_names) == {"gap_pct", "gap_up"}

    def test_lookback(self):
        assert GapFeature().required_lookback == 2
