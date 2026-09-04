"""ML foundation exception hierarchy."""

from alpha.common.errors import DataError


class MLError(DataError):
    """Base exception for all ML foundation failures."""


class DatasetValidationError(MLError):
    """Dataset construction or validation failed."""


class LabelGenerationError(MLError):
    """Label generation failed (insufficient data, invalid horizon)."""


class TrainTestSplitError(MLError):
    """Train/test split configuration or execution failed."""


class ModelTrainingError(MLError):
    """Model training failed during fitting."""


class ModelEvaluationError(MLError):
    """Model evaluation metrics computation failed."""


class ModelPredictionError(MLError):
    """Model prediction or inference failed."""
