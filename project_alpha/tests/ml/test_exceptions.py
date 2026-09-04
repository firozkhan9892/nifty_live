"""Tests for ML exceptions."""

import pytest

from alpha.ml.exceptions import (
    DatasetValidationError,
    LabelGenerationError,
    MLError,
    ModelEvaluationError,
    ModelTrainingError,
    TrainTestSplitError,
)


class TestMLExceptions:
    def test_base_inherits_exception(self):
        assert issubclass(MLError, Exception)

    def test_dataset_validation_inherits(self):
        assert issubclass(DatasetValidationError, MLError)

    def test_label_generation_inherits(self):
        assert issubclass(LabelGenerationError, MLError)

    def test_split_inherits(self):
        assert issubclass(TrainTestSplitError, MLError)

    def test_training_inherits(self):
        assert issubclass(ModelTrainingError, MLError)

    def test_evaluation_inherits(self):
        assert issubclass(ModelEvaluationError, MLError)

    def test_catch_via_base(self):
        with pytest.raises(MLError):
            raise DatasetValidationError("bad data")
        with pytest.raises(MLError):
            raise LabelGenerationError("bad label")
        with pytest.raises(MLError):
            raise TrainTestSplitError("bad split")
