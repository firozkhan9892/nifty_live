"""Tests for dataset builder."""

import datetime

import numpy as np
import pytest

from alpha.intelligence.features.models import FeatureSet, FeatureVector
from alpha.ml.dataset import DatasetBuilder, build_supervised_dataset
from alpha.ml.exceptions import DatasetValidationError
from alpha.ml.models import DatasetConfig, LabelConfig, LabelType, SupervisedDataset

T1 = datetime.datetime(2024, 1, 1, 9, 15, tzinfo=datetime.timezone.utc)
T2 = datetime.datetime(2024, 1, 2, 9, 15, tzinfo=datetime.timezone.utc)
T3 = datetime.datetime(2024, 1, 3, 9, 15, tzinfo=datetime.timezone.utc)
T4 = datetime.datetime(2024, 1, 4, 9, 15, tzinfo=datetime.timezone.utc)
T5 = datetime.datetime(2024, 1, 5, 9, 15, tzinfo=datetime.timezone.utc)


def _feature_set(n=5):
    """Create a simple FeatureSet with two features."""
    features = ["rsi_14", "log_return_1"]
    all_ts = [T1, T2, T3, T4, T5]
    vectors = []
    for i in range(n):
        v = FeatureVector(
            timestamp=all_ts[i],
            features={"rsi_14": 50.0 + i * 2.0, "log_return_1": 0.01 * i},
        )
        vectors.append(v)
    return FeatureSet(instrument="NIFTY", timeframe="1d", vectors=vectors)


_SMALL = DatasetConfig(min_samples=1)


class TestDatasetBuilderInit:
    def test_default_config(self):
        builder = DatasetBuilder()
        assert builder._label_config.horizon == 1


class TestDatasetBuilderBuild:
    def test_empty_feature_set(self):
        fs = FeatureSet(instrument="NIFTY", timeframe="1d")
        builder = DatasetBuilder()
        with pytest.raises(DatasetValidationError, match="Empty"):
            builder.build(fs)

    def test_no_features(self):
        vectors = [FeatureVector(timestamp=T1)]
        fs = FeatureSet(instrument="NIFTY", timeframe="1d", vectors=vectors)
        builder = DatasetBuilder()
        with pytest.raises(DatasetValidationError, match="no features"):
            builder.build(fs)

    def test_build_with_close_prices(self):
        fs = _feature_set(5)
        closes = [100.0, 102.0, 104.0, 103.0, 105.0]
        builder = DatasetBuilder(label_config=LabelConfig(horizon=1), dataset_config=_SMALL)
        builder.set_close_prices(closes)
        dataset = builder.build(fs)
        assert isinstance(dataset, SupervisedDataset)
        assert len(dataset) > 0
        assert "rsi_14" in dataset.feature_names

    def test_build_with_horizon_2(self):
        fs = _feature_set(5)
        closes = [100.0, 102.0, 104.0, 103.0, 105.0]
        builder = DatasetBuilder(label_config=LabelConfig(horizon=2), dataset_config=_SMALL)
        builder.set_close_prices(closes)
        dataset = builder.build(fs)
        # With 5 candles and horizon=2, last 2 samples have NaN labels and are dropped
        assert len(dataset) <= 3

    def test_regression_label_type(self):
        fs = _feature_set(5)
        closes = [100.0, 102.0, 104.0, 103.0, 105.0]
        builder = DatasetBuilder(
            label_config=LabelConfig(horizon=1, label_type=LabelType.REGRESSION),
            dataset_config=_SMALL,
        )
        builder.set_close_prices(closes)
        dataset = builder.build(fs)
        assert len(dataset) > 0
        # Labels should be floats (future return %), not 0/1/2
        for lbl in dataset.labels:
            assert not np.isnan(lbl)

    def test_min_samples_filter(self):
        fs = _feature_set(5)
        closes = [100.0, 102.0, 104.0, 103.0, 105.0]
        builder = DatasetBuilder(
            label_config=LabelConfig(horizon=1),
            dataset_config=DatasetConfig(min_samples=100),
        )
        builder.set_close_prices(closes)
        with pytest.raises(DatasetValidationError, match="Only 4 valid"):
            builder.build(fs)

    def test_feature_column_subset(self):
        fs = _feature_set(5)
        closes = [100.0, 102.0, 104.0, 103.0, 105.0]
        builder = DatasetBuilder(
            dataset_config=DatasetConfig(feature_columns=["rsi_14"], min_samples=1),
        )
        builder.set_close_prices(closes)
        dataset = builder.build(fs)
        assert dataset.feature_names == ["rsi_14"]

    def test_feature_column_missing_raises(self):
        fs = _feature_set(5)
        closes = [100.0, 102.0, 104.0, 103.0, 105.0]
        builder = DatasetBuilder(
            dataset_config=DatasetConfig(feature_columns=["nonexistent"]),
        )
        builder.set_close_prices(closes)
        with pytest.raises(DatasetValidationError, match="nonexistent"):
            builder.build(fs)


class TestBuildSupervisedDataset:
    def test_convenience_function(self):
        fs = _feature_set(5)
        closes = [100.0, 102.0, 104.0, 103.0, 105.0]
        dataset = build_supervised_dataset(fs, closes, dataset_config=_SMALL)
        assert isinstance(dataset, SupervisedDataset)
        assert len(dataset) > 0

    def test_instrument_preserved(self):
        fs = _feature_set(5)
        closes = [100.0, 102.0, 104.0, 103.0, 105.0]
        dataset = build_supervised_dataset(fs, closes, dataset_config=_SMALL)
        assert dataset.instrument == "NIFTY"
        assert dataset.timeframe == "1d"
