"""Tests for ML pipeline integration.

Uses ``tmp_path`` for an isolated model registry so test artifacts
never pollute the real ``models/`` directory.
"""

from __future__ import annotations

import datetime
from pathlib import Path

from alpha.intelligence.features.models import FeatureSet, FeatureVector
from alpha.ml.models import (
    DatasetConfig,
    LabelConfig,
    LabelType,
    MLConfig,
    SplitMethod,
    TrainingResult,
    TrainTestSplitConfig,
)
from alpha.ml.pipeline import MLPipeline, quick_train
from alpha.ml.registry import ModelRegistry

_SMALL = DatasetConfig(min_samples=1)


def _registry(tmp_path: Path) -> ModelRegistry:
    return ModelRegistry(str(tmp_path / "models"))


T1 = datetime.datetime(2024, 1, 1, 9, 15, tzinfo=datetime.timezone.utc)
T2 = datetime.datetime(2024, 1, 2, 9, 15, tzinfo=datetime.timezone.utc)
T3 = datetime.datetime(2024, 1, 3, 9, 15, tzinfo=datetime.timezone.utc)
T4 = datetime.datetime(2024, 1, 4, 9, 15, tzinfo=datetime.timezone.utc)
T5 = datetime.datetime(2024, 1, 5, 9, 15, tzinfo=datetime.timezone.utc)
T6 = datetime.datetime(2024, 1, 6, 9, 15, tzinfo=datetime.timezone.utc)
T7 = datetime.datetime(2024, 1, 7, 9, 15, tzinfo=datetime.timezone.utc)

TIMESTAMPS = [T1, T2, T3, T4, T5, T6, T7]


def _feature_set(n=7):
    vectors = []
    for i in range(n):
        v = FeatureVector(
            timestamp=TIMESTAMPS[i],
            features={
                "log_return_1": 0.01 * i,
                "rsi_14": 50.0 + i * 5.0,
                "candle_body_frac": 0.5 + 0.05 * i,
            },
        )
        vectors.append(v)
    return FeatureSet(instrument="NIFTY", timeframe="1d", vectors=vectors)


def _close_prices(base=100.0):
    return [base + i * 2.0 for i in range(7)]


class TestMLPipelineInit:
    def test_default_config(self):
        pipeline = MLPipeline()
        assert pipeline.config.enabled is False
        assert pipeline.config.model_type == "majority_class"

    def test_custom_config(self):
        config = MLConfig(enabled=True, model_type="mean_return")
        pipeline = MLPipeline(config=config)
        assert pipeline.config.model_type == "mean_return"


class TestMLPipelineRun:
    def test_successful_run_classification(self, tmp_path):
        config = MLConfig(
            enabled=True,
            model_type="majority_class",
            labels=LabelConfig(horizon=1, label_type=LabelType.CLASSIFICATION),
            split=TrainTestSplitConfig(method=SplitMethod.CHRONOLOGICAL, train_pct=0.7),
            dataset=_SMALL,
        )
        pipeline = MLPipeline(config=config, registry=_registry(tmp_path))
        fs = _feature_set()
        prices = _close_prices()
        result = pipeline.run(fs, prices)
        assert result.success
        assert result.model_type == "majority_class"
        assert "accuracy" in result.train_metrics
        assert "accuracy" in result.test_metrics
        assert result.metadata is not None

    def test_successful_run_regression(self, tmp_path):
        config = MLConfig(
            enabled=True,
            model_type="mean_return",
            labels=LabelConfig(horizon=1, label_type=LabelType.REGRESSION),
            split=TrainTestSplitConfig(method=SplitMethod.CHRONOLOGICAL, train_pct=0.7),
            dataset=_SMALL,
        )
        pipeline = MLPipeline(config=config, registry=_registry(tmp_path))
        fs = _feature_set()
        prices = _close_prices()
        result = pipeline.run(fs, prices)
        assert result.success
        assert "mae" in result.train_metrics

    def test_deterministic(self, tmp_path):
        config = MLConfig(
            enabled=True,
            model_type="majority_class",
            labels=LabelConfig(horizon=1),
            split=TrainTestSplitConfig(method=SplitMethod.CHRONOLOGICAL, train_pct=0.7),
            dataset=_SMALL,
        )
        pipeline = MLPipeline(config=config, registry=_registry(tmp_path))
        fs = _feature_set()
        prices = _close_prices()
        result1 = pipeline.run(fs, prices)
        result2 = pipeline.run(fs, prices)
        assert result1.train_metrics["accuracy"] == result2.train_metrics["accuracy"]

    def test_insufficient_data_handled(self, tmp_path):
        config = MLConfig(
            enabled=True,
            model_type="majority_class",
            dataset=DatasetConfig(min_samples=1000),
            labels=LabelConfig(horizon=1),
        )
        pipeline = MLPipeline(config=config, registry=_registry(tmp_path))
        fs = _feature_set(3)
        prices = _close_prices()[:3]
        result = pipeline.run(fs, prices)
        assert not result.success
        assert result.error_message

    def test_train_test_sizes(self, tmp_path):
        config = MLConfig(
            enabled=True,
            model_type="majority_class",
            labels=LabelConfig(horizon=1),
            split=TrainTestSplitConfig(method=SplitMethod.CHRONOLOGICAL, train_pct=0.7),
            dataset=_SMALL,
        )
        pipeline = MLPipeline(config=config, registry=_registry(tmp_path))
        fs = _feature_set(7)
        prices = _close_prices()
        result = pipeline.run(fs, prices)
        assert result.n_train + result.n_test > 0

    def test_label_distribution(self, tmp_path):
        config = MLConfig(
            enabled=True,
            model_type="majority_class",
            labels=LabelConfig(horizon=1, flat_threshold_pct=0.5),
            split=TrainTestSplitConfig(method=SplitMethod.CHRONOLOGICAL, train_pct=0.7),
            dataset=_SMALL,
        )
        pipeline = MLPipeline(config=config, registry=_registry(tmp_path))
        fs = _feature_set(7)
        prices = _close_prices()
        result = pipeline.run(fs, prices)
        assert "UP" in result.label_distribution or "DOWN" in result.label_distribution


class TestQuickTrain:
    def test_basic(self, tmp_path):
        fs = _feature_set(7)
        prices = _close_prices()
        result = quick_train(fs, prices, model_type="majority_class",
                             dataset_config=_SMALL, registry=_registry(tmp_path))
        assert isinstance(result, TrainingResult)
        assert result.success
        assert result.model_type == "majority_class"

    def test_classification_task(self, tmp_path):
        fs = _feature_set(7)
        prices = _close_prices()
        result = quick_train(fs, prices, model_type="majority_class", horizon=1,
                             dataset_config=_SMALL, registry=_registry(tmp_path))
        assert "accuracy" in result.test_metrics

    def test_instrument_preserved(self, tmp_path):
        fs = _feature_set(7)
        prices = _close_prices()
        result = quick_train(fs, prices, instrument="NIFTY", timeframe="1d",
                             dataset_config=_SMALL, registry=_registry(tmp_path))
        assert result.metadata.instrument == "NIFTY"
        assert result.metadata.timeframe == "1d"


class TestMLPredict:
    def test_sklearn_train_save_load_predict(self, tmp_path):
        """Train a sklearn model, persist it, load it, and verify predict()."""
        vectors = []
        for i in range(20):
            ts = datetime.datetime(2024, 1, i + 1, 9, 15, tzinfo=datetime.timezone.utc)
            v = FeatureVector(
                timestamp=ts,
                features={
                    "log_return_1": 0.01 * (i % 5 - 2),
                    "rsi_14": 50.0 + 4.0 * (i % 7 - 3),
                    "candle_body_frac": 0.5 + 0.05 * (i % 5 - 2),
                },
            )
            vectors.append(v)
        fs = FeatureSet(instrument="NIFTY", timeframe="1d", vectors=vectors)
        prices = [100.0 + 4.0 * (i % 5 - 2) + i * 0.3 for i in range(20)]

        config = MLConfig(
            enabled=True,
            model_type="sklearn",
            labels=LabelConfig(horizon=1, label_type=LabelType.CLASSIFICATION),
            split=TrainTestSplitConfig(method=SplitMethod.CHRONOLOGICAL, train_pct=0.7),
            dataset=_SMALL,
        )
        pipeline = MLPipeline(config=config, registry=_registry(tmp_path))
        result = pipeline.run(fs, prices)
        assert result.success

        model_id = result.model_id
        pred_result = pipeline.predict(model_id, fs)

        assert pred_result.model_id == model_id
        assert len(pred_result.predictions) == len(fs)
        assert all(p in (0.0, 1.0, 2.0) for p in pred_result.predictions)
        if pred_result.probabilities:
            assert all(0.0 <= p <= 1.0 for p in pred_result.probabilities)
        assert len(pred_result.timestamps) == len(fs)
