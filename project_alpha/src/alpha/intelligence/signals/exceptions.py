"""Signal engine exception hierarchy.

All signal exceptions inherit from SignalEngineError which inherits from
alpha.common.errors.DataError for cross-module catch compatibility.
"""

from alpha.common.errors import DataError


class SignalEngineError(DataError):
    """Base exception for all signal engine failures."""


class StrategyConfigError(SignalEngineError):
    """Strategy configuration is invalid or missing required parameters."""


class IndicatorCalculationError(SignalEngineError):
    """Indicator calculation failed (insufficient data, division by zero, etc.)."""


class SignalValidationError(SignalEngineError):
    """Generated signal failed validation (out of range, missing fields, etc.)."""
