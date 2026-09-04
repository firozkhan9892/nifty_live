"""Tests for model registry."""

import json
import tempfile

import pytest

from alpha.ml.models import (
    DatasetConfig,
    LabelConfig,
    ModelMetadata,
    TrainingResult,
    TrainTestSplitConfig,
)
from alpha.ml.registry import ModelRegistry


@pytest.fixture
def registry():
    tmp_dir = tempfile.mkdtemp()
    return ModelRegistry(base_path=tmp_dir)


class TestModelRegistry:
    def test_save_metadata(self, registry):
        meta = ModelMetadata(
            model_type="MajorityClassClassifier",
            label_config=LabelConfig(),
            dataset_config=DatasetConfig(),
            split_config=TrainTestSplitConfig(),
            n_train_samples=100,
            n_features=5,
            feature_names=["rsi_14", "log_return_1"],
        )
        path = registry.save_metadata(meta)
        assert path.exists()
        data = json.loads(path.read_text())
        assert data["model_type"] == "MajorityClassClassifier"
        assert data["n_train_samples"] == 100

    def test_save_metrics(self, registry):
        metrics = {
            "train_accuracy": 0.85,
            "test_accuracy": 0.80,
            "n_train": 100,
            "n_test": 50,
        }
        path = registry.save_metrics("test-model-001", metrics)
        assert path.exists()
        data = json.loads(path.read_text())
        assert data["train_accuracy"] == 0.85

    def test_load_metadata(self, registry):
        meta = ModelMetadata(
            model_type="MajorityClassClassifier",
            label_config=LabelConfig(),
            dataset_config=DatasetConfig(),
            split_config=TrainTestSplitConfig(),
        )
        registry.save_metadata(meta)
        loaded = registry.load_metadata(meta.model_id)
        assert loaded.model_type == "MajorityClassClassifier"
        assert loaded.model_id == meta.model_id

    def test_load_nonexistent_raises(self, registry):
        with pytest.raises(Exception):
            registry.load_metadata("nonexistent")

    def test_load_metrics(self, registry):
        registry.save_metrics("test-002", {"accuracy": 0.9})
        loaded = registry.load_metrics("test-002")
        assert loaded["accuracy"] == 0.9

    def test_model_exists(self, registry):
        meta = ModelMetadata(
            model_type="A",
            label_config=LabelConfig(),
            dataset_config=DatasetConfig(),
            split_config=TrainTestSplitConfig(),
        )
        registry.save_metadata(meta)
        assert registry.model_exists(meta.model_id)
        assert not registry.model_exists("nonexistent")

    def test_list_models(self, registry):
        assert registry.list_models() == []
        meta = ModelMetadata(
            model_type="A",
            label_config=LabelConfig(),
            dataset_config=DatasetConfig(),
            split_config=TrainTestSplitConfig(),
        )
        registry.save_metadata(meta)
        ids = registry.list_models()
        assert meta.model_id in ids

    def test_save_training_result(self, registry):
        meta = ModelMetadata(
            model_type="MC",
            label_config=LabelConfig(),
            dataset_config=DatasetConfig(),
            split_config=TrainTestSplitConfig(),
        )
        result = TrainingResult(
            model_id=meta.model_id,
            model_type="MC",
            success=True,
            train_metrics={"accuracy": 0.85},
            test_metrics={"accuracy": 0.80},
            metadata=meta,
        )
        paths = registry.save_training_result(result)
        assert "metadata" in paths
        assert "metrics" in paths
        assert paths["metadata"].exists()
        assert paths["metrics"].exists()
