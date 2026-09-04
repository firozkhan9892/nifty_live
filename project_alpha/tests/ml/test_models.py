"""Tests for ML domain models."""

import datetime

from alpha.ml.models import (
    DatasetConfig,
    DatasetSplit,
    LabelConfig,
    LabelType,
    MLConfig,
    ModelMetadata,
    PredictionResult,
    SplitMethod,
    SupervisedDataset,
    TrainingResult,
    TrainTestSplitConfig,
)


class TestLabelConfig:
    def test_defaults(self):
        c = LabelConfig()
        assert c.horizon == 1
        assert c.flat_threshold_pct == 0.5
        assert c.label_type == LabelType.CLASSIFICATION

    def test_custom(self):
        c = LabelConfig(horizon=5, flat_threshold_pct=1.0, label_type=LabelType.REGRESSION)
        assert c.horizon == 5
        assert c.label_type == LabelType.REGRESSION


class TestDatasetConfig:
    def test_defaults(self):
        c = DatasetConfig()
        assert c.min_samples == 50
        assert c.drop_na_features is True

    def test_feature_columns_none_by_default(self):
        c = DatasetConfig()
        assert c.feature_columns is None


class TestTrainTestSplitConfig:
    def test_defaults(self):
        c = TrainTestSplitConfig()
        assert c.method == SplitMethod.CHRONOLOGICAL
        assert c.train_pct == 0.7

    def test_walk_forward(self):
        c = TrainTestSplitConfig(method=SplitMethod.WALK_FORWARD, n_splits=5)
        assert c.method == SplitMethod.WALK_FORWARD
        assert c.n_splits == 5


class TestMLConfig:
    def test_defaults(self):
        c = MLConfig()
        assert c.enabled is False
        assert c.model_type == "majority_class"

    def test_nested_configs(self):
        c = MLConfig(enabled=True, model_type="mean_return")
        assert c.enabled
        assert c.dataset.min_samples == 50
        assert c.labels.horizon == 1


class TestModelMetadata:
    def test_basic(self):
        m = ModelMetadata(
            model_type="MajorityClassClassifier",
            label_config=LabelConfig(),
            dataset_config=DatasetConfig(),
            split_config=TrainTestSplitConfig(),
        )
        assert m.model_type == "MajorityClassClassifier"
        assert m.n_train_samples == 0
        assert m.model_id

    def test_id_generated(self):
        m1 = ModelMetadata(
            model_type="A",
            label_config=LabelConfig(),
            dataset_config=DatasetConfig(),
            split_config=TrainTestSplitConfig(),
        )
        m2 = ModelMetadata(
            model_type="A",
            label_config=LabelConfig(),
            dataset_config=DatasetConfig(),
            split_config=TrainTestSplitConfig(),
        )
        assert m1.model_id != m2.model_id


class TestTrainingResult:
    def test_success_default(self):
        r = TrainingResult()
        assert r.success is False
        assert r.n_train == 0

    def test_with_metrics(self):
        r = TrainingResult(
            model_id="test-001",
            model_type="MC",
            success=True,
            train_metrics={"accuracy": 0.85},
            test_metrics={"accuracy": 0.80},
            n_train=100,
            n_test=50,
        )
        assert r.success
        assert r.train_metrics["accuracy"] == 0.85


class TestPredictionResult:
    def test_basic(self):
        ts = datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc)
        r = PredictionResult(
            model_id="m1",
            timestamps=[ts],
            predictions=[2.0],
            actuals=[2.0],
        )
        assert r.predictions == [2.0]


class TestSupervisedDataset:
    def test_empty(self):
        ds = SupervisedDataset()
        assert len(ds) == 0
        assert ds.n_features == 0

    def test_with_data(self):
        ds = SupervisedDataset(
            features=[[1.0, 2.0], [3.0, 4.0]],
            labels=[2.0, 0.0],
            timestamps=[
                datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc),
                datetime.datetime(2024, 1, 2, tzinfo=datetime.timezone.utc),
            ],
            feature_names=["rsi_14", "log_return_1"],
            instrument="NIFTY",
        )
        assert len(ds) == 2
        assert ds.n_features == 2
        assert ds.is_classification

    def test_class_distribution(self):
        ds = SupervisedDataset(
            features=[[1.0], [2.0], [3.0], [4.0]],
            labels=[2.0, 2.0, 0.0, 1.0],
            timestamps=[datetime.datetime(2024, 1, i + 1, tzinfo=datetime.timezone.utc) for i in range(4)],
        )
        dist = ds.class_distribution
        assert dist["UP"] == 2
        assert dist["DOWN"] == 1
        assert dist["FLAT"] == 1


class TestDatasetSplit:
    def test_basic(self):
        split = DatasetSplit(fold_index=0, train_indices=[0, 1, 2], test_indices=[3, 4])
        assert split.fold_index == 0
        assert len(split.train_indices) == 3
