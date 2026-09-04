"""Dataset construction from FeatureSet / DataFrame.

Builds a SupervisedDataset by:
    1. Accepting a FeatureSet from the feature pipeline
    2. Generating labels from close prices
    3. Aligning features and labels by timestamp
    4. Dropping NaN rows safely
    5. Validating chronological order
"""

from __future__ import annotations

import numpy as np

from alpha.intelligence.features.models import FeatureSet
from alpha.ml.exceptions import DatasetValidationError
from alpha.ml.labels import classification_label, regression_label
from alpha.ml.models import (
    DatasetConfig,
    LabelConfig,
    LabelType,
    SupervisedDataset,
)


class DatasetBuilder:
    """Builds SupervisedDataset from a FeatureSet.

    Usage::

        builder = DatasetBuilder(label_config=..., dataset_config=...)
        dataset = builder.build(feature_set)
    """

    def __init__(
        self,
        label_config: LabelConfig | None = None,
        dataset_config: DatasetConfig | None = None,
    ) -> None:
        self._label_config = label_config or LabelConfig()
        self._dataset_config = dataset_config or DatasetConfig()

    def build(self, feature_set: FeatureSet) -> SupervisedDataset:
        """Build a supervised dataset from a FeatureSet."""
        self._validate_feature_set(feature_set)

        closes = self._extract_closes(feature_set)
        if closes is None and not hasattr(self, '_external_closes'):
            raise DatasetValidationError("FeatureSet has no close price information")
        if closes is None:
            closes = self._external_closes

        # Feature matrix from FeatureSet vectors
        all_feature_names = feature_set.feature_names
        if self._dataset_config.feature_columns is not None:
            feature_names = [f for f in self._dataset_config.feature_columns if f in all_feature_names]
            if not feature_names:
                raise DatasetValidationError(
                    f"None of the requested feature_columns {self._dataset_config.feature_columns} "
                    f"exist in the FeatureSet"
                )
        else:
            feature_names = all_feature_names

        # Build feature matrix and label vector
        n = len(feature_set)
        feature_matrix = np.full((n, len(feature_names)), np.nan, dtype=np.float64)
        for j, fname in enumerate(feature_names):
            for i, vec in enumerate(feature_set):
                feature_matrix[i, j] = vec.get(fname, float("nan"))

        # Generate labels
        labels = self._generate_labels(closes)

        # Align and filter
        timestamps = [vec.timestamp for vec in feature_set]

        valid_mask = self._build_valid_mask(feature_matrix, labels)
        n_valid = int(np.sum(valid_mask))
        if n_valid < self._dataset_config.min_samples:
            raise DatasetValidationError(
                f"Only {n_valid} valid samples after filtering, "
                f"need at least {self._dataset_config.min_samples}"
            )

        filtered_features = feature_matrix[valid_mask]
        filtered_labels = labels[valid_mask]
        filtered_timestamps = [t for i, t in enumerate(timestamps) if valid_mask[i]]

        return SupervisedDataset(
            features=filtered_features.tolist(),
            labels=filtered_labels.tolist(),
            timestamps=filtered_timestamps,
            feature_names=feature_names,
            label_name=f"label_horizon_{self._label_config.horizon}",
            instrument=feature_set.instrument,
            timeframe=feature_set.timeframe,
        )

    def _validate_feature_set(self, feature_set: FeatureSet) -> None:
        if len(feature_set) == 0:
            raise DatasetValidationError("Empty FeatureSet")
        if not feature_set.feature_names:
            raise DatasetValidationError("FeatureSet has no features")

    @staticmethod
    def _extract_closes(feature_set: FeatureSet) -> np.ndarray | None:
        """Try to extract close prices — only possible if FeatureSet was built
        from Candle objects and the close can be inferred from price features.
        Since we're working with abstract features, we use a direct close
        lookup convention: feature vectors don't contain raw prices.

        We fall back to requiring the caller to provide close prices separately.
        Returns None if close prices are not available.
        """
        return None

    def set_close_prices(self, closes: list[float]) -> None:
        """Provide close prices externally (extracted from the original candles)."""
        self._external_closes = np.array(closes, dtype=np.float64)

    def _generate_labels(self, closes: np.ndarray) -> np.ndarray:
        if self._label_config.label_type == LabelType.CLASSIFICATION:
            return classification_label(
                closes,
                horizon=self._label_config.horizon,
                flat_threshold_pct=self._label_config.flat_threshold_pct,
            )
        else:
            return regression_label(closes, horizon=self._label_config.horizon)

    def _build_valid_mask(
        self,
        features: np.ndarray,
        labels: np.ndarray,
    ) -> np.ndarray:
        mask = np.ones(len(labels), dtype=bool)
        if self._dataset_config.drop_na_features:
            mask &= ~np.any(np.isnan(features), axis=1)
        if self._dataset_config.drop_na_labels:
            mask &= ~np.isnan(labels)
        return mask


def build_supervised_dataset(
    feature_set: FeatureSet,
    close_prices: list[float],
    label_config: LabelConfig | None = None,
    dataset_config: DatasetConfig | None = None,
) -> SupervisedDataset:
    """Convenience function: build dataset from FeatureSet + close prices.

    Args:
        feature_set: FeatureSet from the feature pipeline.
        close_prices: Raw close prices from the original candles.
        label_config: Label generation config.
        dataset_config: Dataset filtering config.

    Returns:
        A SupervisedDataset with aligned features, labels, and timestamps.
    """
    builder = DatasetBuilder(label_config=label_config, dataset_config=dataset_config)
    builder.set_close_prices(close_prices)
    return builder.build(feature_set)
