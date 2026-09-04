"""Baseline models for quantitative research.

Provides simple, safe models that work without sklearn:
    - MajorityClassClassifier: always predicts the most common class
    - MeanReturnRegressor: always predicts the mean return
    - MovingAverageDirectionClassifier: uses MA crossover logic
    - SklearnAdapter: wraps any sklearn classifier (optional dependency)

All models implement the Estimator interface:
    - fit(X, y)
    - predict(X)
"""

from __future__ import annotations

import logging
from typing import Any

import numpy as np
import numpy.typing as npt

from alpha.ml.exceptions import ModelTrainingError

logger = logging.getLogger(__name__)

FloatArray = npt.NDArray[np.float64]


# ---------------------------------------------------------------------------
# Estimator ABC (duck-typed to avoid forcing an import-only ABC)
# ---------------------------------------------------------------------------


class BaseEstimator:
    """Base class for all baseline models.

    Subclasses must implement fit() and predict().
    """

    def fit(self, X: FloatArray, y: FloatArray) -> BaseEstimator:
        raise NotImplementedError

    def predict(self, X: FloatArray) -> FloatArray:
        raise NotImplementedError

    def __sklearn_is_fitted__(self) -> bool:
        return True


# ---------------------------------------------------------------------------
# MajorityClassClassifier
# ---------------------------------------------------------------------------


class MajorityClassClassifier(BaseEstimator):
    """Always predicts the majority class from training data.

    Useful as a minimum-performance baseline.
    """

    def __init__(self) -> None:
        self._majority_class: float = 0.0
        self._class_counts: dict[float, int] = {}
        self._fitted = False

    def fit(self, X: FloatArray, y: FloatArray) -> MajorityClassClassifier:
        if len(y) == 0:
            raise ModelTrainingError("Cannot fit on empty label vector")
        unique, counts = np.unique(y, return_counts=True)
        self._class_counts = {float(k): int(v) for k, v in zip(unique, counts)}
        self._majority_class = float(unique[np.argmax(counts)])
        self._fitted = True
        return self

    def predict(self, X: FloatArray) -> FloatArray:
        if not self._fitted:
            raise ModelTrainingError("Model not fitted")
        return np.full(len(X), self._majority_class, dtype=np.float64)

    @property
    def majority_class(self) -> float:
        return self._majority_class

    @property
    def class_counts(self) -> dict[float, int]:
        return dict(self._class_counts)


# ---------------------------------------------------------------------------
# MeanReturnRegressor
# ---------------------------------------------------------------------------


class MeanReturnRegressor(BaseEstimator):
    """Always predicts the mean of training labels.

    Useful as a minimum-performance regression baseline.
    """

    def __init__(self) -> None:
        self._mean: float = 0.0
        self._std: float = 0.0
        self._fitted = False

    def fit(self, X: FloatArray, y: FloatArray) -> MeanReturnRegressor:
        if len(y) == 0:
            raise ModelTrainingError("Cannot fit on empty label vector")
        self._mean = float(np.mean(y))
        self._std = float(np.std(y))
        self._fitted = True
        return self

    def predict(self, X: FloatArray) -> FloatArray:
        if not self._fitted:
            raise ModelTrainingError("Model not fitted")
        return np.full(len(X), self._mean, dtype=np.float64)

    @property
    def mean(self) -> float:
        return self._mean

    @property
    def std(self) -> float:
        return self._std


# ---------------------------------------------------------------------------
# MovingAverageDirectionClassifier
# ---------------------------------------------------------------------------


class MovingAverageDirectionClassifier(BaseEstimator):
    """Direction classifier based on short/long MA crossover.

    Predicts UP(2) when short_MA > long_MA, DOWN(0) otherwise.
    Requires price-like features to be available.
    """

    def __init__(self, short_window: int = 5, long_window: int = 20) -> None:
        self._short_window = short_window
        self._long_window = long_window
        self._fitted = False

    def fit(self, X: FloatArray, y: FloatArray) -> MovingAverageDirectionClassifier:
        self._fitted = True
        return self

    def predict(self, X: FloatArray) -> FloatArray:
        if not self._fitted:
            raise ModelTrainingError("Model not fitted")
        raise NotImplementedError(
            "MovingAverageDirectionClassifier requires price series. "
            "Use predict_from_prices(prices) instead."
        )

    def predict_from_prices(self, prices: FloatArray) -> FloatArray:
        """Predict direction from raw price series."""
        n = len(prices)
        result = np.full(n, np.nan, dtype=np.float64)
        for i in range(self._long_window - 1, n):
            short_ma = float(np.mean(prices[i - self._short_window + 1 : i + 1]))
            long_ma = float(np.mean(prices[i - self._long_window + 1 : i + 1]))
            result[i] = 2.0 if short_ma > long_ma else 0.0
        return result


# ---------------------------------------------------------------------------
# SklearnAdapter (optional dependency)
# ---------------------------------------------------------------------------


class SklearnAdapter(BaseEstimator):
    """Wraps a sklearn-compatible classifier in a pipeline with an imputer and scaler.

    Defaults to a
    ``Pipeline(SimpleImputer → StandardScaler → LogisticRegression(max_iter=1000))``
    when no model is provided. The imputer and scaler are fit on training
    data only, then applied to both train and test splits.

    The imputer uses the ``median`` strategy so residual NaN values (e.g. a
    partial row that survived dataset-level filtering) are filled with the
    per-column training median. ``keep_empty_features`` ensures an entirely
    empty column is filled with ``fill_value`` (0.0) instead of producing NaN,
    so training never fails on a column with no observed values.
    """

    def __init__(self, sklearn_model: Any | None = None) -> None:
        if sklearn_model is None:
            try:
                from sklearn.impute import SimpleImputer
                from sklearn.linear_model import LogisticRegression
                from sklearn.pipeline import Pipeline
                from sklearn.preprocessing import StandardScaler

                sklearn_model = Pipeline([
                    ("imputer", SimpleImputer(strategy="median", keep_empty_features=True)),
                    ("scaler", StandardScaler()),
                    ("clf", LogisticRegression(max_iter=1000)),
                ])
            except ImportError:
                pass
        self._pipeline = sklearn_model
        self._fitted = False
        logger.warning(
            "This model shows only +2.6%% over baseline (FLAT) accuracy on "
            "historical NIFTY daily data — not validated for live trading, "
            "use for research/scaffold purposes only."
        )

    def save_pipeline(self, path: str) -> None:
        import joblib
        joblib.dump(self._pipeline, path)

    @staticmethod
    def load_pipeline(path: str) -> SklearnAdapter:
        import joblib
        pipeline = joblib.load(path)
        adapter = SklearnAdapter(sklearn_model=pipeline)
        adapter._fitted = True
        return adapter

    def fit(self, X: FloatArray, y: FloatArray) -> SklearnAdapter:
        try:
            import sklearn  # noqa: F401
        except ImportError:
            raise ModelTrainingError("No sklearn available")
        if self._pipeline is None:
            raise ModelTrainingError("No sklearn model provided to adapter")
        self._pipeline.fit(X, y)
        self._fitted = True
        return self

    def predict(self, X: FloatArray) -> FloatArray:
        if not self._fitted:
            raise ModelTrainingError("Sklearn model not fitted")
        return np.array(self._pipeline.predict(X), dtype=np.float64)

    def predict_proba(self, X: FloatArray) -> FloatArray | None:
        if not self._fitted:
            raise ModelTrainingError("Sklearn model not fitted")
        if hasattr(self._pipeline, "predict_proba"):
            probs = self._pipeline.predict_proba(X)
            if probs.shape[1] >= 2:
                return np.array(probs[:, 1], dtype=np.float64)
        return None


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------


def create_baseline_model(model_type: str) -> BaseEstimator:
    """Create a baseline model by type name."""
    if model_type == "random_forest":
        try:
            from sklearn.ensemble import RandomForestClassifier
        except ImportError:
            raise ModelTrainingError("sklearn not available — cannot create random_forest")
        return SklearnAdapter(
            sklearn_model=RandomForestClassifier(n_estimators=100, max_depth=10),
        )

    mapping: dict[str, type[BaseEstimator]] = {
        "majority_class": MajorityClassClassifier,
        "mean_return": MeanReturnRegressor,
        "ma_direction": MovingAverageDirectionClassifier,
        "sklearn": SklearnAdapter,
    }
    cls = mapping.get(model_type)
    if cls is None:
        raise ModelTrainingError(f"Unknown model type: {model_type}")
    return cls()
