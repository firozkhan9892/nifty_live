"""Tests for label generation."""

import numpy as np
import pytest

from alpha.ml.exceptions import LabelGenerationError
from alpha.ml.labels import (
    classification_label,
    future_return,
    regression_label,
)


class TestFutureReturn:
    def test_basic(self):
        prices = np.array([100.0, 105.0, 110.0, 115.0, 120.0])
        labels = future_return(prices, horizon=1)
        expected = (prices[1:] / prices[:-1] - 1.0) * 100.0
        np.testing.assert_allclose(labels[:-1], expected)
        assert np.isnan(labels[-1])

    def test_horizon_2(self):
        prices = np.array([100.0, 102.0, 104.0, 106.0, 108.0])
        labels = future_return(prices, horizon=2)
        assert not np.isnan(labels[0])
        assert not np.isnan(labels[1])
        assert not np.isnan(labels[2])
        assert np.isnan(labels[3])
        assert np.isnan(labels[4])
        expected = (prices[2] / prices[0] - 1.0) * 100.0
        assert labels[0] == pytest.approx(expected)

    def test_insufficient_data(self):
        prices = np.array([100.0, 101.0])
        labels = future_return(prices, horizon=3)
        assert np.all(np.isnan(labels))

    def test_single_candle(self):
        labels = future_return(np.array([100.0]), horizon=1)
        assert np.isnan(labels[0])

    def test_negative_horizon_raises(self):
        with pytest.raises(LabelGenerationError):
            future_return(np.array([100.0, 101.0]), horizon=0)


class TestClassificationLabel:
    def test_up_label(self):
        prices = np.array([100.0, 110.0, 105.0, 95.0])
        labels = classification_label(prices, horizon=1, flat_threshold_pct=2.0)
        assert labels[0] == 2.0  # UP: (110/100 - 1) * 100 = 10% > 2%
        assert labels[1] == 0.0  # DOWN: (105/110 - 1) * 100 = -4.5% < -2%
        assert labels[2] == 0.0  # DOWN: (95/105 - 1) * 100 = -9.5% < -2%
        assert np.isnan(labels[3])

    def test_flat_threshold(self):
        prices = np.array([100.0, 100.5, 101.0])
        labels = classification_label(prices, horizon=1, flat_threshold_pct=1.0)
        # (100.5/100-1)*100 = 0.5% < 1% → FLAT = 1.0
        assert labels[0] == 1.0
        # (101/100.5-1)*100 = 0.5% < 1% → FLAT = 1.0
        assert labels[1] == 1.0

    def test_all_up(self):
        prices = np.array([100.0, 110.0, 121.0, 133.1])
        labels = classification_label(prices, horizon=1, flat_threshold_pct=0.5)
        assert labels[0] == 2.0
        assert labels[1] == 2.0
        assert labels[2] == 2.0
        assert np.isnan(labels[3])

    def test_all_down(self):
        prices = np.array([133.1, 121.0, 110.0, 100.0])
        labels = classification_label(prices, horizon=1, flat_threshold_pct=0.5)
        assert labels[0] == 0.0
        assert labels[1] == 0.0
        assert labels[2] == 0.0

    def test_negative_threshold_raises(self):
        with pytest.raises(LabelGenerationError):
            classification_label(np.array([100.0, 101.0]), flat_threshold_pct=-1.0)


class TestRegressionLabel:
    def test_same_as_future_return(self):
        prices = np.array([100.0, 105.0, 110.0])
        r1 = regression_label(prices, horizon=1)
        r2 = future_return(prices, horizon=1)
        np.testing.assert_array_equal(r1, r2)
