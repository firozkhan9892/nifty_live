"""Feature engineering exception hierarchy."""

from alpha.common.errors import DataError


class FeatureEngineeringError(DataError):
    """Base exception for all feature engineering failures."""


class FeatureCalculationError(FeatureEngineeringError):
    """Feature calculation failed (insufficient data, numerical instability)."""


class FeatureValidationError(FeatureEngineeringError):
    """Feature data failed schema or range validation."""


class DataLeakageError(FeatureEngineeringError):
    """A feature used future data it should not have access to."""


class InsufficientFeatureDataError(FeatureEngineeringError):
    """Not enough historical data to compute the requested feature."""
