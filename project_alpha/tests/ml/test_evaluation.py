"""Tests for model evaluation metrics."""

import numpy as np
import pytest

from alpha.ml.evaluation import (
    classification_metrics,
    confusion_matrix,
    directional_accuracy,
    evaluate,
    regression_metrics,
    trading_metrics,
)
from alpha.ml.exceptions import ModelEvaluationError


class TestClassificationMetrics:
    def test_perfect_accuracy(self):
        y_true = np.array([2.0, 2.0, 0.0, 0.0, 1.0])
        y_pred = np.array([2.0, 2.0, 0.0, 0.0, 1.0])
        metrics = classification_metrics(y_true, y_pred)
        assert metrics["accuracy"] == 1.0

    def test_accuracy_50pct(self):
        y_true = np.array([2.0, 2.0, 0.0, 0.0])
        y_pred = np.array([2.0, 0.0, 2.0, 0.0])
        metrics = classification_metrics(y_true, y_pred)
        assert metrics["accuracy"] == 0.5

    def test_precision_recall_f1(self):
        y_true = np.array([2.0, 2.0, 0.0, 0.0])
        y_pred = np.array([2.0, 2.0, 2.0, 0.0])
        metrics = classification_metrics(y_true, y_pred)
        # TP=2, FP=1, FN=0
        # precision = 2/3, recall = 2/2 = 1.0, f1 = 2*(2/3)*1/(2/3+1) = 0.8
        assert metrics["precision"] == pytest.approx(0.666666, abs=1e-5)
        assert metrics["recall"] == 1.0
        assert metrics["f1"] == pytest.approx(0.8, abs=1e-5)

    def test_all_same_class(self):
        y_true = np.array([2.0, 2.0, 2.0])
        y_pred = np.array([2.0, 2.0, 2.0])
        metrics = classification_metrics(y_true, y_pred)
        assert metrics["accuracy"] == 1.0
        assert metrics["precision"] == 1.0

    def test_nan_handling(self):
        y_true = np.array([2.0, np.nan, 0.0])
        y_pred = np.array([2.0, 2.0, np.nan])
        metrics = classification_metrics(y_true, y_pred)
        assert metrics["n_samples"] == 1

    def test_empty_after_nan_removal_raises(self):
        y_true = np.array([np.nan])
        y_pred = np.array([np.nan])
        with pytest.raises(ModelEvaluationError):
            classification_metrics(y_true, y_pred)

    def test_mismatched_length_raises(self):
        with pytest.raises(ModelEvaluationError):
            classification_metrics(np.array([1.0]), np.array([1.0, 2.0]))


class TestRegressionMetrics:
    def test_perfect(self):
        y_true = np.array([1.0, 2.0, 3.0])
        y_pred = np.array([1.0, 2.0, 3.0])
        metrics = regression_metrics(y_true, y_pred)
        assert metrics["mae"] == 0.0
        assert metrics["rmse"] == 0.0

    def test_mae_rmse(self):
        y_true = np.array([1.0, 2.0, 3.0])
        y_pred = np.array([2.0, 3.0, 4.0])
        metrics = regression_metrics(y_true, y_pred)
        assert metrics["mae"] == 1.0
        assert metrics["rmse"] == pytest.approx(1.0)


class TestDirectionalAccuracy:
    def test_all_correct(self):
        y_true = np.array([1.0, -2.0, 3.0])
        y_pred = np.array([2.0, -1.0, 5.0])
        acc = directional_accuracy(y_true, y_pred)
        assert acc == 1.0

    def test_all_wrong(self):
        y_true = np.array([1.0, -2.0])
        y_pred = np.array([-1.0, 2.0])
        acc = directional_accuracy(y_true, y_pred)
        assert acc == 0.0


class TestTradingMetrics:
    def test_all_long_signals(self):
        y_true = np.array([2.0, 2.0, 0.0])
        y_pred = np.array([2.0, 2.0, 2.0])
        metrics = trading_metrics(y_true, y_pred)
        assert metrics["long_signal_pct"] == 100.0
        assert metrics["short_signal_pct"] == 0.0
        assert metrics["hit_rate"] == pytest.approx(2.0 / 3.0)

    def test_hit_rate(self):
        y_true = np.array([2.0, 2.0, 2.0, 0.0])
        y_pred = np.array([2.0, 2.0, 0.0, 2.0])
        metrics = trading_metrics(y_true, y_pred)
        # UP predictions at indices 0, 1, 3; hits at 0, 1 → 2/3
        assert metrics["hit_rate"] == pytest.approx(2.0 / 3.0)


class TestConfusionMatrix:
    def test_basic(self):
        y_true = np.array([2.0, 2.0, 0.0, 0.0])
        y_pred = np.array([2.0, 0.0, 2.0, 0.0])
        cm = confusion_matrix(y_true, y_pred, labels=[0.0, 2.0])
        assert cm["labels"] == [0.0, 2.0]
        mat = np.array(cm["matrix"])
        # row=actual, col=predicted
        # 0.0 actual: 1 correct (down), 1 wrong (up)
        # 2.0 actual: 1 correct (up), 1 wrong (down)
        assert mat[0, 0] == 1  # true DOWN predicted DOWN
        assert mat[0, 1] == 1  # true DOWN predicted UP
        assert mat[1, 0] == 1  # true UP predicted DOWN
        assert mat[1, 1] == 1  # true UP predicted UP


class TestEvaluate:
    def test_classification(self):
        y_true = np.array([2.0, 2.0, 0.0, 0.0])
        y_pred = np.array([2.0, 2.0, 2.0, 0.0])
        result = evaluate(y_true, y_pred, task="classification")
        assert "accuracy" in result
        assert "precision" in result
        assert "directional_accuracy" in result
        assert "hit_rate" in result

    def test_regression(self):
        y_true = np.array([1.0, 2.0, 3.0])
        y_pred = np.array([1.0, 2.0, 3.0])
        result = evaluate(y_true, y_pred, task="regression")
        assert "mae" in result
        assert "rmse" in result
        assert "directional_accuracy" in result

    def test_unknown_task_raises(self):
        with pytest.raises(ModelEvaluationError, match="Unknown"):
            evaluate(np.array([1.0]), np.array([1.0]), task="unknown")
