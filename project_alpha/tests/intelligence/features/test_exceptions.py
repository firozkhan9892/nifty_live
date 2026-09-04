"""Tests for feature engineering exceptions."""

import pytest

from alpha.intelligence.features.exceptions import (
    DataLeakageError,
    FeatureCalculationError,
    FeatureEngineeringError,
    FeatureValidationError,
    InsufficientFeatureDataError,
)


class TestFeatureExceptions:
    def test_base_inherits_exception(self):
        assert issubclass(FeatureEngineeringError, Exception)

    def test_calculation_inherits_base(self):
        assert issubclass(FeatureCalculationError, FeatureEngineeringError)

    def test_validation_inherits_base(self):
        assert issubclass(FeatureValidationError, FeatureEngineeringError)

    def test_leakage_inherits_base(self):
        assert issubclass(DataLeakageError, FeatureEngineeringError)

    def test_insufficient_data_inherits_base(self):
        assert issubclass(InsufficientFeatureDataError, FeatureEngineeringError)

    def test_catch_via_base(self):
        with pytest.raises(FeatureEngineeringError):
            raise FeatureCalculationError("bad calc")
        with pytest.raises(FeatureEngineeringError):
            raise DataLeakageError("leak")
        with pytest.raises(FeatureEngineeringError):
            raise InsufficientFeatureDataError("short data")
