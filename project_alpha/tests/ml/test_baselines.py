"""Tests for baseline models."""

import numpy as np
import pytest

from alpha.ml.baselines import (
    MajorityClassClassifier,
    MeanReturnRegressor,
    MovingAverageDirectionClassifier,
    SklearnAdapter,
    create_baseline_model,
)
from alpha.ml.exceptions import ModelTrainingError


class TestMajorityClassClassifier:
    def test_binary_classification(self):
        X = np.array([[1.0], [2.0], [3.0], [4.0]])
        y = np.array([2.0, 2.0, 0.0, 0.0])  # 2 UP, 2 DOWN
        model = MajorityClassClassifier()
        model.fit(X, y)
        preds = model.predict(X)
        # 2.0 and 0.0 both appear twice, first max is 2.0
        assert np.all(preds == 2.0) or np.all(preds == 0.0)

    def test_clear_majority(self):
        X = np.array([[1.0], [2.0], [3.0]])
        y = np.array([2.0, 2.0, 0.0])
        model = MajorityClassClassifier()
        model.fit(X, y)
        preds = model.predict(np.array([[5.0], [6.0]]))
        assert np.all(preds == 2.0)

    def test_empty_y_raises(self):
        with pytest.raises(ModelTrainingError):
            MajorityClassClassifier().fit(np.array([]), np.array([]))

    def test_unfitted_raises(self):
        with pytest.raises(ModelTrainingError):
            MajorityClassClassifier().predict(np.array([[1.0]]))

    def test_properties(self):
        X = np.array([[1.0], [2.0], [3.0], [4.0]])
        y = np.array([2.0, 2.0, 0.0, 0.0])
        model = MajorityClassClassifier()
        model.fit(X, y)
        assert model.class_counts == {2.0: 2, 0.0: 2}
        assert model.majority_class in (0.0, 2.0)


class TestMeanReturnRegressor:
    def test_predicts_mean(self):
        X = np.array([[1.0], [2.0], [3.0]])
        y = np.array([10.0, 20.0, 30.0])
        model = MeanReturnRegressor()
        model.fit(X, y)
        preds = model.predict(np.array([[4.0], [5.0]]))
        assert np.all(preds == 20.0)

    def test_empty_y_raises(self):
        with pytest.raises(ModelTrainingError):
            MeanReturnRegressor().fit(np.array([]), np.array([]))

    def test_properties(self):
        X = np.array([[1.0], [2.0], [3.0]])
        y = np.array([1.0, 2.0, 3.0])
        model = MeanReturnRegressor()
        model.fit(X, y)
        assert model.mean == 2.0

    def test_unfitted_raises(self):
        with pytest.raises(ModelTrainingError):
            MeanReturnRegressor().predict(np.array([[1.0]]))


class TestMovingAverageDirectionClassifier:
    def test_predict_from_prices_uptrend(self):
        prices = np.array([100.0, 102.0, 104.0, 106.0, 108.0, 110.0])
        model = MovingAverageDirectionClassifier(short_window=2, long_window=3)
        preds = model.predict_from_prices(prices)
        # First long_window-1 predictions should be NaN
        assert np.isnan(preds[1])
        # Later predictions should be UP since price is rising
        assert preds[-1] == 2.0

    def test_predict_from_prices_downtrend(self):
        prices = np.array([110.0, 108.0, 106.0, 104.0, 102.0, 100.0])
        model = MovingAverageDirectionClassifier(short_window=2, long_window=3)
        preds = model.predict_from_prices(prices)
        assert preds[-1] == 0.0

    def test_predict_raises_not_implemented(self):
        model = MovingAverageDirectionClassifier()
        model.fit(np.array([[1.0]]), np.array([2.0]))
        with pytest.raises(NotImplementedError):
            model.predict(np.array([[1.0]]))


class TestCreateBaselineModel:
    def test_majority_class(self):
        model = create_baseline_model("majority_class")
        assert isinstance(model, MajorityClassClassifier)

    def test_mean_return(self):
        model = create_baseline_model("mean_return")
        assert isinstance(model, MeanReturnRegressor)

    def test_sklearn(self):
        model = create_baseline_model("sklearn")
        assert isinstance(model, SklearnAdapter)

    def test_unknown_raises(self):
        with pytest.raises(ModelTrainingError, match="Unknown"):
            create_baseline_model("nonexistent")


class TestSklearnAdapter:
    def test_default_logistic_regression(self):
        X = np.array([[1.0], [2.0], [3.0], [4.0], [5.0]])
        y = np.array([2.0, 2.0, 0.0, 0.0, 2.0])
        adapter = SklearnAdapter()
        adapter.fit(X, y)
        preds = adapter.predict(np.array([[1.5], [3.5]]))
        assert preds.shape == (2,)
        assert all(p in (0.0, 2.0) for p in preds)
