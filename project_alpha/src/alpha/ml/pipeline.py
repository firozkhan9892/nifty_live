"""ML Pipeline — end-to-end training workflow.

Builds dataset, trains model, evaluates, returns TrainingResult.
Deterministic and audit-logged.
"""

from __future__ import annotations

import logging
import time

import numpy as np
import numpy.typing as npt

from alpha.intelligence.features.models import FeatureSet
from alpha.ml.baselines import SklearnAdapter, create_baseline_model
from alpha.ml.dataset import DatasetBuilder
from alpha.ml.evaluation import evaluate
from alpha.ml.exceptions import (
    DatasetValidationError,
    MLError,
    ModelEvaluationError,
    ModelPredictionError,
    ModelTrainingError,
    TrainTestSplitError,
)
from alpha.ml.models import (
    DatasetConfig,
    LabelConfig,
    LabelType,
    MLConfig,
    ModelMetadata,
    PredictionResult,
    SplitMethod,
    TrainingResult,
    TrainTestSplitConfig,
)
from alpha.ml.registry import ModelRegistry
from alpha.ml.split import create_splits

logger = logging.getLogger(__name__)
FloatArray = npt.NDArray[np.float64]


class MLPipeline:
    """End-to-end machine learning pipeline for quantitative research.

    Flow:
        1. Build SupervisedDataset from FeatureSet + close prices
        2. Split chronologically
        3. Train baseline model
        4. Evaluate on train + test
        5. Save to registry
        6. Return TrainingResult
    """

    def __init__(
        self,
        config: MLConfig | None = None,
        registry: ModelRegistry | None = None,
    ) -> None:
        self._config = config or MLConfig()
        self._registry = registry or ModelRegistry(self._config.registry_path)
        self._dataset_builder = DatasetBuilder(
            label_config=self._config.labels,
            dataset_config=self._config.dataset,
        )

    def run(
        self,
        feature_set: FeatureSet,
        close_prices: list[float],
        instrument: str = "",
        timeframe: str = "",
    ) -> TrainingResult:
        """Run the full training pipeline.

        Args:
            feature_set: FeatureSet from the feature pipeline.
            close_prices: Close prices from the original candles (aligned with feature_set).
            instrument: Instrument identifier.
            timeframe: Timeframe identifier.

        Returns:
            TrainingResult with metrics, metadata, and model info.
        """
        start_time = time.time()

        try:
            # Step 1: Build dataset
            self._dataset_builder.set_close_prices(close_prices)
            dataset = self._dataset_builder.build(feature_set)

            # Step 2: Chronological split
            splits = create_splits(
                dataset.timestamps,
                self._config.split,
            )
            if not splits:
                raise TrainTestSplitError("No splits generated")

            split = splits[0]  # Primary split for training

            # Step 3: Train model
            X_train = np.array([dataset.features[i] for i in split.train_indices], dtype=np.float64)
            y_train = np.array([dataset.labels[i] for i in split.train_indices], dtype=np.float64)
            X_test = np.array([dataset.features[i] for i in split.test_indices], dtype=np.float64)
            y_test = np.array([dataset.labels[i] for i in split.test_indices], dtype=np.float64)

            model = create_baseline_model(self._config.model_type)
            model.fit(X_train, y_train)

            # Step 4: Evaluate
            y_train_pred = model.predict(X_train)
            y_test_pred = model.predict(X_test)

            task = "classification" if dataset.is_classification else "regression"
            train_metrics = evaluate(y_train, y_train_pred, task=task)
            test_metrics = evaluate(y_test, y_test_pred, task=task)

            # Step 5: Build metadata
            metadata = ModelMetadata(
                model_type=self._config.model_type,
                label_config=self._config.labels,
                dataset_config=self._config.dataset,
                split_config=self._config.split,
                n_train_samples=len(y_train),
                n_test_samples=len(y_test),
                n_features=dataset.n_features,
                feature_names=dataset.feature_names,
                instrument=instrument or dataset.instrument,
                timeframe=timeframe or dataset.timeframe,
            )

            result = TrainingResult(
                model_id=metadata.model_id,
                model_type=self._config.model_type,
                success=True,
                train_metrics=train_metrics,
                test_metrics=test_metrics,
                n_train=len(y_train),
                n_test=len(y_test),
                label_distribution=dataset.class_distribution,
                metadata=metadata,
                elapsed_seconds=round(time.time() - start_time, 4),
            )

            # Step 6: Save trained model binary
            if hasattr(model, "save_pipeline"):
                model_dir = self._registry.model_dir(metadata.model_id)
                model_dir.mkdir(parents=True, exist_ok=True)
                model.save_pipeline(str(model_dir / "pipeline.joblib"))

            # Step 7: Save metadata/metrics to registry
            self._registry.save_training_result(result)

            return result

        except (DatasetValidationError, TrainTestSplitError, ModelTrainingError, ModelEvaluationError) as e:
            return TrainingResult(
                success=False,
                error_message=str(e),
                model_type=self._config.model_type,
                elapsed_seconds=round(time.time() - start_time, 4),
            )

    def predict(
        self,
        model_id: str,
        feature_set: FeatureSet,
    ) -> PredictionResult:
        """Run inference with a previously trained model.

        Loads the persisted pipeline (scaler + classifier), applies it
        to the provided FeatureSet, and returns predictions with
        confidence scores.

        Args:
            model_id: The model ID returned by a prior training run.
            feature_set: FeatureSet with the same feature names as training.

        Returns:
            PredictionResult with class labels and probabilities.
        """
        model_dir = self._registry.model_dir(model_id)
        pipeline_path = model_dir / "pipeline.joblib"
        if not pipeline_path.exists():
            raise ModelPredictionError(
                f"No saved pipeline found for model {model_id} "
                f"(expected at {pipeline_path})"
            )

        model = SklearnAdapter.load_pipeline(str(pipeline_path))

        # Validate feature names match training-time expectations
        try:
            meta = self._registry.load_metadata(model_id)
        except MLError:
            logger.warning("No metadata found for model %s — skipping feature validation", model_id)
            meta = None

        if meta and meta.feature_names:
            expected = meta.feature_names
            got = feature_set.feature_names
            if expected != got:
                missing = sorted(set(expected) - set(got))
                extra = sorted(set(got) - set(expected))
                parts = [
                    f"Feature mismatch for model {model_id}: "
                    f"expected {len(expected)} features, got {len(got)}."
                ]
                if missing:
                    parts.append(f"Missing: {missing}")
                if extra:
                    parts.append(f"Extra: {extra}")
                raise ModelPredictionError(" ".join(parts))

        # Build feature matrix using the MODEL's expected column order
        feature_names = meta.feature_names if (meta and meta.feature_names) else feature_set.feature_names
        X = np.array([
            [v.features.get(f, float("nan")) for f in feature_names]
            for v in feature_set.vectors
        ], dtype=np.float64)

        preds = model.predict(X)
        probs = model.predict_proba(X)

        return PredictionResult(
            model_id=model_id,
            timestamps=[v.timestamp for v in feature_set.vectors],
            predictions=[float(p) for p in preds],
            probabilities=[float(p) for p in probs] if probs is not None else None,
        )

    @property
    def config(self) -> MLConfig:
        return self._config

    @property
    def registry(self) -> ModelRegistry:
        return self._registry


def quick_train(
    feature_set: FeatureSet,
    close_prices: list[float],
    model_type: str = "majority_class",
    horizon: int = 1,
    instrument: str = "",
    timeframe: str = "",
    dataset_config: DatasetConfig | None = None,
    registry: ModelRegistry | None = None,
) -> TrainingResult:
    """Quick one-shot training with sensible defaults.

    Args:
        feature_set: FeatureSet from feature pipeline.
        close_prices: Close prices aligned with feature_set.
        model_type: Baseline model type ('majority_class', 'mean_return', 'ma_direction').
        horizon: Label generation horizon.
        instrument: Instrument identifier.
        timeframe: Timeframe identifier.
        dataset_config: Optional custom dataset config.

    Returns:
        TrainingResult with metrics.
    """
    config = MLConfig(
        enabled=True,
        labels=LabelConfig(horizon=horizon, label_type=LabelType.CLASSIFICATION),
        split=TrainTestSplitConfig(method=SplitMethod.CHRONOLOGICAL, train_pct=0.7),
        model_type=model_type,
        dataset=dataset_config or DatasetConfig(),
    )
    pipeline = MLPipeline(config=config, registry=registry)
    return pipeline.run(feature_set, close_prices, instrument=instrument, timeframe=timeframe)
